"""「指定資料夾」的本機搜尋：把資料夾裡的 .pptx/.pdf/.docx/.txt/.md/.ipynb/.py/.csv 切成小段，用關鍵字比對（BM25）找最相關的幾段。

全部在你電腦上做，不連網、不用額外模型。中文用「每兩個字一組」比對，英文/數字用整個字。
索引存在程式資料夾的 .kb-cache，檔案沒改過就不用重讀。
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
from array import array
import re
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .documents import KB_SUFFIXES, MissingPackage, extract_units

log = logging.getLogger("voicecue.kb")

SKIP_DIRS = {"node_modules", "__pycache__", "venv", ".venv", ".git", "$recycle.bin", "system volume information",
             "site-packages", ".ipynb_checkpoints"}
MAX_FILES = 20000                # 最多讀幾個檔
MAX_LIST = 200000                # 掃資料夾時最多看幾個檔名（超過就不再往下掃）
MAX_FILE_BYTES = 40 * 1024 * 1024
MAX_FILE_CHARS = 40000           # 一個檔最多收前面幾個字（很長的 log、匯出檔不會塞滿索引）
MAX_CSV_CHARS = 6000             # 表格檔多半是數字，只收欄位名稱和前幾列
MAX_CHUNKS = 250000              # 整個索引最多幾段（約佔 1～2 GB 記憶體）
CHUNK = 500
OVERLAP = 100
CACHE_VERSION = 3                # 1.1.0：多存每個檔的標題和小標（給資料夾目錄用）
MAP_KEYWORDS = 8                 # 目錄裡每個檔列幾個關鍵詞
SUMMARY_WHERE = "AI 摘要"

# 先讀「文件和筆記」，再讀程式碼，最後才讀表格；檔案很多時重要的不會被擠掉
PRIORITY = {".pptx": 0, ".pdf": 0, ".docx": 0, ".md": 0, ".markdown": 0, ".txt": 0, ".ipynb": 0,
            ".py": 1, ".csv": 2}

_CJK = re.compile(r"[㐀-鿿豈-﫿]+")
_LATIN = re.compile(r"[a-z0-9][a-z0-9_.+-]*", re.I)

STOP = {"的", "了", "是", "在", "和", "與", "及", "或", "the", "a", "an", "of", "to", "and", "in", "is", "for"}

# 口語問句裡常見、但對搜尋沒幫助的字：含這些字的兩字詞不拿去搜尋（例如「是怎」「怎麼」「麼來」「來的」）
FUNC_CHARS = set("的了是在和與及或也都就還嗎呢吧啊呀喔哦欸跟這那哪些我你妳他她它們什麼怎樣誰看說講想請幫沒")


def tokenize(text: str) -> list[str]:
    text = text.lower()
    toks = [t.strip(".-+_") for t in _LATIN.findall(text)]
    toks = [t for t in toks if t and t not in STOP]
    for run in _CJK.findall(text):
        if len(run) == 1:
            if run not in STOP:
                toks.append(run)
            continue
        toks.extend(run[i:i + 2] for i in range(len(run) - 1))
    return toks


def query_tokens(query: str) -> list[str]:
    """問句 → 拿去搜尋的詞：去掉口語虛字組成的兩字詞和單字，重複的只留一個。"""
    out: list[str] = []
    for t in tokenize(query):
        if _CJK.fullmatch(t):
            if len(t) < 2 or any(ch in FUNC_CHARS for ch in t):
                continue
        elif len(t) == 1 and not t.isdigit():
            continue
        if t not in out:
            out.append(t)
    return out


def is_weak_query(query: str) -> bool:
    """問句裡幾乎沒有可以拿去搜尋的詞（例如只說了「幫我在資料夾內搜尋相關內容」）。"""
    toks = [t for t in query_tokens(query) if not (t.isdigit() and len(t) == 1)]
    return len(toks) < 2


def chunk_text(text: str, size: int = CHUNK, overlap: int = OVERLAP) -> list[str]:
    text = re.sub(r"[ \t]+", " ", text).strip()
    if len(text) <= size:
        return [text] if text else []
    out, start = [], 0
    while start < len(text):
        end = min(len(text), start + size)
        # 盡量在換行或句號斷開
        if end < len(text):
            cut = max(text.rfind("\n", start + size // 2, end), text.rfind("。", start + size // 2, end))
            if cut > start:
                end = cut + 1
        out.append(text[start:end].strip())
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return [c for c in out if c]


_MD_HEAD = re.compile(r"^\s{0,3}#{1,4}\s+(.+?)\s*#*\s*$", re.M)
_PY_DEF = re.compile(r"^(?:class|def|async\s+def)\s+([A-Za-z_]\w*)", re.M)


def _short(t: str, n: int = 40) -> str:
    t = " ".join(str(t).split())
    return t if len(t) <= n else t[:n - 1] + "…"


def outline(suffix: str, units) -> tuple[str, list[str]]:
    """一個檔的「標題」和「小標」：簡報用每張的標題、Word 用標題樣式、Markdown／筆記本用 # 開頭的行、
    Python 用 class／def 名稱、表格用欄位名稱。看不出來就是空的。units 是 documents.Unit 清單。"""
    suffix = suffix.lower()
    heads: list[str] = []
    title = ""
    if suffix in (".pptx", ".docx", ".pdf"):
        for u in units:
            t = _short(u.title or "")
            if t and len(t) >= 2 and t not in heads:
                heads.append(t)
        title = heads[0] if heads else ""
    elif suffix in (".md", ".markdown", ".txt", ".ipynb"):
        for u in units:
            for m in _MD_HEAD.finditer(u.text):
                t = _short(m.group(1))
                if t and t not in heads:
                    heads.append(t)
        title = heads[0] if heads else ""
    elif suffix == ".py":
        first = units[0].text if units else ""
        m = re.match(r'\s*(?:#[^\n]*\n\s*)*(?:\"\"\"|\'\'\')\s*([^\n]+)', first)
        title = _short(m.group(1).strip().strip("\"'").strip()) if m else ""
        for u in units:
            for m in _PY_DEF.finditer(u.text):
                if m.group(1) not in heads:
                    heads.append(m.group(1))
    elif suffix == ".csv":
        first = units[0].text.splitlines()[0] if units and units[0].text else ""
        title = _short("欄位：" + first, 60) if first else ""
    if not title and units:
        line = next((ln.strip() for u in units for ln in u.text.splitlines() if ln.strip()), "")
        title = _short(line.lstrip("#").strip())
    if heads and heads[0] == title:
        heads = heads[1:]
    return title, heads[:12]


@dataclass
class FileInfo:
    """資料夾目錄裡的一行：一個檔在講什麼的「索引卡」。"""
    file: str
    folder: str
    sig: str
    title: str = ""
    heads: list = field(default_factory=list)
    keywords: list = field(default_factory=list)
    summary: str = ""          # AI 一句話摘要（有開才有）
    cut: bool = False

    @property
    def name(self) -> str:
        return re.split(r"[\\/]", self.file.rstrip("\\/"))[-1]

    @property
    def rel(self) -> str:
        try:
            r = os.path.relpath(self.file, self.folder)
        except ValueError:
            return self.name
        base = re.split(r"[\\/]", self.folder.rstrip("\\/"))[-1]
        return self.name if r == "." else (base + "/" + r.replace("\\", "/"))


_CODE_WORDS = {"def", "class", "return", "else", "elif", "if", "int", "str", "self", "import", "from", "for", "not",
               "none", "true", "false", "try", "except", "with", "as", "lambda", "print", "len", "range", "list",
               "dict", "float", "bool", "pass", "while", "break", "continue", "yield", "is", "or", "and", "in"}


def _keyword_ok(t: str) -> bool:
    if _CJK.fullmatch(t):
        return len(t) >= 2 and not any(ch in FUNC_CHARS for ch in t)
    return (len(t) >= 2 and t not in _CODE_WORDS and not re.fullmatch(r"[\d.\-_/:+]+", t)
            and not re.fullmatch(r"[0-9a-f]{8,}", t))


def pick_keywords(tf: Counter, file_df: Counter, n_files: int, text: str, k: int = MAP_KEYWORDS) -> list[str]:
    """tf-idf 挑一個檔的關鍵詞。中文是兩字一組，相鄰的會試著接回原詞（例如「咖啡」「啡豆」→「咖啡豆」）。"""
    cand = []
    for t, f in tf.items():
        if not _keyword_ok(t) or (f < 2 and _CJK.fullmatch(t)):   # 中文兩字組只出現一次多半是斷錯的
            continue
        cand.append((f * math.log(1 + n_files / max(file_df.get(t, 1), 1)), t))
    cand.sort(key=lambda x: (-x[0], x[1]))
    top = [t for _, t in cand[:k * 3]]
    low = text.lower()
    words: list[str] = []
    used: set[str] = set()
    for t in top:
        if t in used:
            continue
        w = t
        if _CJK.fullmatch(t):
            grown = True
            while grown and len(w) < 8:
                grown = False
                for nxt in top:
                    if nxt not in used and nxt != t and _CJK.fullmatch(nxt) and nxt[0] == w[-1] and low.count(w + nxt[1]) >= 2:
                        w += nxt[1]
                        used.add(nxt)
                        grown = True
                        break
                for prv in top:
                    if prv not in used and prv != t and _CJK.fullmatch(prv) and prv[1] == w[0] and low.count(prv[0] + w) >= 2:
                        w = prv[0] + w
                        used.add(prv)
                        grown = True
                        break
        used.add(t)
        if any(w in x for x in words):
            continue
        words = [x for x in words if x not in w]
        words.append(w)
        if len(words) >= k:
            break
    return words


@dataclass
class Chunk:
    file: str        # 完整路徑
    folder: str      # 屬於哪個指定資料夾
    where: str       # 「第 3 頁」之類
    text: str
    length: int = 0


@dataclass
class Hit:
    file: str
    where: str
    text: str
    score: float

    @property
    def name(self) -> str:
        return re.split(r"[\\/]", self.file.rstrip("\\/"))[-1]


class KnowledgeBase:
    def __init__(self, cache_dir: Path | None = None):
        self.cache_dir = cache_dir
        self.chunks: list[Chunk] = []
        self.df: Counter = Counter()
        self.avg_len = 1.0
        self.folders: list[str] = []
        self.files_indexed = 0
        self.skipped: list[str] = []      # 讀不了的檔（含原因）
        self.limits: list[str] = []       # 碰到上限而沒讀完的說明（不是讀不了）
        self.postings: dict[str, tuple[array, array]] = {}   # 詞 → (第幾段們, 出現次數們)，用 array 省記憶體
        self.files: dict[str, FileInfo] = {}   # 資料夾目錄：每個讀進來的檔一張索引卡（1.1.0）
        self.file_ranges: dict[str, tuple[int, int]] = {}   # 檔 → 它的段落在 chunks 裡的範圍
        self.seen: dict[str, str] = {}         # 上次掃到的每個檔（含讀不了的）→ 大小:修改時間，用來看有沒有改過
        self.summary_lookup = None             # 有設的話：summary_lookup(路徑, sig) → AI 摘要或 None
        self._lock = threading.Lock()

    # ---------- 建索引 ----------
    def _cache_file(self) -> Path | None:
        if not self.cache_dir:
            return None
        return self.cache_dir / "index.json"

    def _load_cache(self) -> dict:
        f = self._cache_file()
        if not f or not f.exists():
            return {}
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            if data.get("v") == CACHE_VERSION:
                return data.get("files", {})
        except Exception:
            pass
        return {}

    def _save_cache(self, files: dict) -> None:
        f = self._cache_file()
        if not f:
            return
        try:
            f.parent.mkdir(parents=True, exist_ok=True)
            tmp = f.with_suffix(".tmp")
            tmp.write_text(json.dumps({"v": CACHE_VERSION, "files": files}, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, f)
        except Exception as e:
            log.warning("索引快取存不了：%s", e)

    @staticmethod
    def list_files(folder: str, limit: int = MAX_FILES) -> list[Path]:
        """回傳要讀的檔：文件和筆記排前面，程式碼其次，表格最後；同一類照路徑排。"""
        found: list[Path] = []
        root = Path(folder)
        if root.is_file():
            return [root] if root.suffix.lower() in KB_SUFFIXES else []
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d.lower() not in SKIP_DIRS)
            for fn in filenames:
                if fn.startswith("~$") or fn.startswith("."):
                    continue          # Office 開檔時的暫存檔
                if Path(fn).suffix.lower() in KB_SUFFIXES:
                    found.append(Path(dirpath) / fn)
            if len(found) >= MAX_LIST:
                break
        found.sort(key=lambda p: (PRIORITY.get(p.suffix.lower(), 1), str(p).lower()))
        return found[:limit] if limit >= 0 else found

    def build(self, folders: list[str], progress=None) -> tuple[int, int]:
        """重建索引。回傳 (檔案數, 段落數)。progress(n_done, n_total) 可選。"""
        folders = [f for f in folders if f]
        cache = self._load_cache()
        new_cache: dict = {}
        chunks: list[Chunk] = []
        skipped: list[str] = []
        limits: list[str] = []
        all_files: list[tuple[str, Path]] = []
        trimmed = 0
        for folder in folders:
            if not Path(folder).exists():
                skipped.append(f"{folder}（找不到這個資料夾）")
                continue
            files = self.list_files(folder, -1)
            room = MAX_FILES - len(all_files)
            if len(files) > room:
                limits.append(f"檔案超過 {MAX_FILES} 個，有 {len(files) - room} 個表格或程式檔沒讀"
                              if all(PRIORITY.get(p.suffix.lower(), 1) > 0 for p in files[room:])
                              else f"檔案超過 {MAX_FILES} 個，後面 {len(files) - room} 個沒讀")
            all_files.extend((folder, p) for p in files[:max(room, 0)])
            if len(all_files) >= MAX_FILES:
                break
        n_files = 0
        seen: dict[str, str] = {}
        infos: dict[str, FileInfo] = {}
        ranges: dict[str, tuple[int, int]] = {}
        for i, (folder, p) in enumerate(all_files):
            if progress:
                progress(i, len(all_files))
            try:
                st = p.stat()
            except OSError:
                continue
            seen[str(p)] = f"{st.st_size}:{int(st.st_mtime)}"
            if st.st_size > MAX_FILE_BYTES:
                skipped.append(f"{p.name}（超過 40 MB）")
                continue
            key = str(p)
            sig = f"{st.st_size}:{int(st.st_mtime)}"
            entry = cache.get(key)
            if not entry or entry.get("sig") != sig:
                try:
                    units = extract_units(p)
                    budget = MAX_CSV_CHARS if p.suffix.lower() == ".csv" else MAX_FILE_CHARS
                    kept, used, cut = [], 0, False
                    for u in units:
                        if not u.text.strip():
                            continue
                        if used >= budget:
                            cut = True
                            break
                        text = u.text[:budget - used]
                        cut = cut or len(text) < len(u.text)
                        kept.append([u.label, text])
                        used += len(text)
                    title, heads = outline(p.suffix, units)
                    entry = {"sig": sig, "units": kept, "cut": cut, "title": title, "heads": heads}
                except MissingPackage as e:
                    skipped.append(f"{p.name}（{e}）")
                    continue
                except Exception as e:
                    skipped.append(f"{p.name}（讀不了：{type(e).__name__}）")
                    log.info("略過 %s：%s", p, e)
                    continue
            if len(chunks) >= MAX_CHUNKS:
                limits.append(f"索引已滿 {MAX_CHUNKS} 段，剩下 {len(all_files) - i} 個檔沒讀")
                break
            new_cache[key] = entry
            n_files += 1
            trimmed += bool(entry.get("cut"))
            start = len(chunks)
            for label, text in entry["units"]:
                for piece in chunk_text(text):
                    chunks.append(Chunk(file=key, folder=folder, where=label, text=piece))
            info = FileInfo(key, folder, sig, entry.get("title", ""), list(entry.get("heads", [])), cut=bool(entry.get("cut")))
            if self.summary_lookup:
                try:
                    info.summary = self.summary_lookup(key, sig) or ""
                except Exception:
                    info.summary = ""
            if info.summary:                       # AI 摘要也當成一段，問的時候搜得到
                chunks.append(Chunk(file=key, folder=folder, where=SUMMARY_WHERE, text=info.summary))
            infos[key] = info
            ranges[key] = (start, len(chunks))
        if trimmed:
            limits.append(f"{trimmed} 個很長的檔只讀了前面一部分")
        df: Counter = Counter()
        postings: dict[str, tuple[array, array]] = {}
        total = 0
        name_toks: dict[str, list[str]] = {}
        file_tf: dict[str, Counter] = {}
        for idx, c in enumerate(chunks):
            nt = name_toks.get(c.file)
            if nt is None:
                nt = name_toks[c.file] = tokenize(re.split(r"[\\/]", c.file)[-1].replace(".", " "))
            tf = Counter(tokenize(c.text))
            if c.where != SUMMARY_WHERE:
                ftf = file_tf.get(c.file)
                if ftf is None:
                    ftf = file_tf[c.file] = Counter()
                ftf.update(tf)
            tf.update(nt)
            c.length = sum(tf.values())
            total += c.length
            for t, f in tf.items():
                pl = postings.get(t)
                if pl is None:
                    pl = postings[t] = (array("I"), array("H"))
                pl[0].append(idx)
                pl[1].append(min(f, 65535))
        for t, pl in postings.items():
            df[t] = len(pl[0])
        # 資料夾目錄：每個檔挑幾個關鍵詞（在這個檔常出現、在別的檔少見的詞）
        file_df: Counter = Counter()
        for ftf in file_tf.values():
            file_df.update(ftf.keys())
        for key, info in infos.items():
            ftf = file_tf.get(key)
            if ftf:
                a, b = ranges[key]
                sample = "\n".join(chunks[j].text for j in range(a, min(b, a + 40)) if chunks[j].where != SUMMARY_WHERE)
                info.keywords = pick_keywords(ftf, file_df, len(infos), sample)
        del file_tf
        with self._lock:
            self.chunks, self.df, self.postings = chunks, df, postings
            self.avg_len = total / len(chunks) if chunks else 1.0
            self.folders = folders
            self.files_indexed = n_files
            self.skipped = skipped
            self.limits = limits
            self.files, self.file_ranges, self.seen = infos, ranges, seen
        self._save_cache(new_cache)
        return n_files, len(chunks)

    # ---------- 搜尋 ----------
    def search(self, query: str, folders: list[str] | None = None, k: int = 5,
               min_cover: float = 0.4) -> list[Hit]:
        """min_cover：一段至少要對到問句裡多少「份量」的詞才算相關（越少見的詞份量越重）。
        資料夾裡完全沒出現的詞（例如語音辨識聽錯的字）不算進分母，免得整句都找不到。"""
        q = query_tokens(query)
        if not q:
            return []
        with self._lock:
            chunks, df, avg, postings = self.chunks, self.df, self.avg_len, self.postings
        N = len(chunks)
        if not N:
            return []
        present = [t for t in q if df.get(t, 0) > 0]
        if not present:
            return []
        want = {os.path.normcase(os.path.abspath(f)) for f in folders} if folders else None
        k1, b = 1.4, 0.75
        idf = {t: math.log(1 + (N - df[t] + 0.5) / (df[t] + 0.5)) for t in present}
        total_w = sum(idf.values())
        score: dict[int, float] = {}
        got: dict[int, float] = {}
        for t in present:
            w = idf[t]
            ids, fs = postings.get(t, ((), ()))
            for idx, f in zip(ids, fs):
                ln = chunks[idx].length
                score[idx] = score.get(idx, 0.0) + w * f * (k1 + 1) / (f + k1 * (1 - b + b * ln / avg))
                got[idx] = got.get(idx, 0.0) + w
        scored: list[tuple[float, Chunk]] = []
        folder_ok: dict[str, bool] = {}
        for idx, sc in score.items():
            if got[idx] / total_w < min_cover:
                continue
            c = chunks[idx]
            if want is not None:
                ok = folder_ok.get(c.folder)
                if ok is None:
                    ok = folder_ok[c.folder] = os.path.normcase(os.path.abspath(c.folder)) in want
                if not ok:
                    continue
            scored.append((sc, c))
        scored.sort(key=lambda x: -x[0])
        hits: list[Hit] = []
        per_file: Counter = Counter()
        for s, c in scored:
            if per_file[c.file] >= 2:          # 同一個檔最多兩段，免得被一份檔洗版
                continue
            per_file[c.file] += 1
            hits.append(Hit(c.file, c.where, c.text, s))
            if len(hits) >= k:
                break
        return hits

    def summary(self) -> str:
        return f"資料夾索引：{self.files_indexed} 個檔、{len(self.chunks)} 段"

    # ---------- 1.1.0：檔案改了沒、資料夾目錄 ----------
    def scan(self, folders: list[str] | None = None) -> dict[str, str]:
        """只看檔名、大小、修改時間（不讀內容），很快。回傳 路徑 → 大小:修改時間。"""
        folders = [f for f in (self.folders if folders is None else folders) if f]
        out: dict[str, str] = {}
        for folder in folders:
            if not Path(folder).exists():
                continue
            for p in self.list_files(folder, -1):
                if len(out) >= MAX_FILES:
                    return out
                try:
                    st = p.stat()
                except OSError:
                    continue
                out[str(p)] = f"{st.st_size}:{int(st.st_mtime)}"
        return out

    def changes(self, folders: list[str] | None = None) -> tuple[int, int, int]:
        """跟上次建索引比：(新增, 改過, 刪掉) 幾個檔。"""
        with self._lock:
            old = dict(self.seen)
            same_folders = folders is None or [f for f in folders if f] == self.folders
        if not same_folders:
            return (1, 0, 0)
        now = self.scan(folders)
        added = sum(1 for k in now if k not in old)
        changed = sum(1 for k, v in now.items() if k in old and old[k] != v)
        removed = sum(1 for k in old if k not in now)
        return added, changed, removed

    def needs_rebuild(self, folders: list[str] | None = None) -> bool:
        return any(self.changes(folders))

    def file_sample(self, path: str, max_chars: int = 1500) -> str:
        """一個檔開頭的內容（給 AI 寫摘要用），從已經讀進來的段落拼。"""
        with self._lock:
            chunks, rng = self.chunks, self.file_ranges.get(path)
        if not rng:
            return ""
        out, used, last = [], 0, ""
        for j in range(*rng):
            c = chunks[j]
            if c.where == SUMMARY_WHERE:
                continue
            t = c.text
            if last and OVERLAP and t[:OVERLAP] and t[:OVERLAP] in last:
                t = t[OVERLAP:]                    # 相鄰兩段有重疊，去掉重複的開頭
            out.append(t)
            used += len(t)
            last = c.text
            if used >= max_chars:
                break
        return "\n".join(out)[:max_chars]

    def map_lines(self, folders: list[str] | None = None, query: str = "") -> list[tuple[float, FileInfo]]:
        with self._lock:
            infos = list(self.files.values())
        if folders:
            want = {os.path.normcase(os.path.abspath(f)) for f in folders}
            infos = [i for i in infos if os.path.normcase(os.path.abspath(i.folder)) in want]
        q = query_tokens(query) if query else []
        scored = []
        for order, info in enumerate(infos):
            sc = 0.0
            if q:
                hay = tokenize(" ".join([info.name.replace(".", " "), info.title, " ".join(info.heads),
                                         " ".join(info.keywords), info.summary]))
                hs = set(hay)
                sc = sum(1.0 for t in q if t in hs)
            scored.append((sc, order, info))
        scored.sort(key=lambda x: (-x[0], x[1]))
        return [(sc, info) for sc, _, info in scored]

    def folder_map(self, folders: list[str] | None = None, query: str = "", max_chars: int = 3000) -> str:
        """資料夾目錄（給大腦看的文字）：每個檔一行，路徑｜標題｜小標｜關鍵詞｜AI 摘要。
        有 query 時，跟問題有關的檔排前面。太長就截斷，最後寫還有幾個沒列。"""
        rows = self.map_lines(folders, query)
        if not rows:
            return ""
        kinds = Counter(Path(i.file).suffix.lower().lstrip(".") or "其他" for _, i in rows)
        head = f"資料夾目錄（共 {len(rows)} 個檔：" + "、".join(f"{k} {n} 個" for k, n in kinds.most_common()) + "）"
        out = [head]
        used = len(head)
        shown = 0
        for _, info in rows:
            parts = [info.rel]
            if info.title and info.title not in info.name:
                parts.append(f"標題：{info.title}")
            if info.heads:
                parts.append("小標：" + "、".join(info.heads[:5]))
            if info.keywords:
                parts.append("關鍵詞：" + " ".join(info.keywords[:MAP_KEYWORDS]))
            if info.summary:
                parts.append(f"摘要：{info.summary}")
            line = "- " + "｜".join(parts)
            if used + len(line) + 1 > max_chars and shown:
                break
            out.append(line[:max_chars])
            used += len(line) + 1
            shown += 1
        if shown < len(rows):
            out.append(f"（還有 {len(rows) - shown} 個檔沒列出來）")
        return "\n".join(out)


COMMAND_WORDS = [
    "幫我", "請你", "請", "麻煩", "可以", "能不能", "在資料夾內", "在資料夾裡", "在資料夾", "資料夾內", "資料夾裡",
    "資料夾", "我的資料", "電腦裡", "本機", "檔案裡", "文件裡", "知識庫", "搜尋", "搜索", "查一下", "查詢", "查",
    "找一下", "相關的", "相關內容", "相關資料", "相關", "內容", "資料", "如果", "沒有的話", "沒有再", "找不到再",
    "沒找到再", "再去", "網路上", "網路", "上網", "網上", "線上", "google", "谷歌", "找", "補充", "一下", "的話",
    "然後", "先", "再", "去", "看看", "這塊", "這邊", "這個", "那塊", "那個", "右上角", "左上角", "右下角", "左下角",
    "右邊", "左邊", "上面", "下面", "中間", "看一下", "幫忙", "告訴我", "說明", "解釋", "部分", "地方",
]


def clean_query(transcript: str, extra: str = "") -> str:
    q = transcript.lower()
    for w in sorted(COMMAND_WORDS, key=len, reverse=True):
        q = q.replace(w.lower(), " ")
    q = re.sub(r"第\s*\d+\s*[頁張段]", " ", q)
    q = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", q)          # 保留 3.2 這種小數點
    q = re.sub(r"[，。、？！,?!「」\"']", " ", q)
    q = re.sub(r"\s+", " ", q).strip()
    return (q + " " + extra).strip()


def cache_dir_for(app_dir: Path) -> Path:
    return app_dir / ".kb-cache"
