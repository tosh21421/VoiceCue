"""資料夾的「AI 一句話摘要」（1.1.0）：請目前選的大腦替每個檔寫一句話，說這個檔在講什麼。

- 預設打開，可以在設定關掉；第一次要把檔案內容送出去之前，先跳一次確認（列出檔案數和用哪個模型）。
- 摘要存在 .kb-cache/summaries.json，用「大小:修改時間」判斷檔案改過沒；沒改過的不會再送。
- 每次最多送開頭約 1200 字，一次問 5 個檔。
- 用雲端大腦時，檔案開頭的內容會送到那家服務；機密資料請改用本機模型或關掉摘要。
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
from pathlib import Path

log = logging.getLogger("voicecue.kb_summary")

STORE_VERSION = 1
BATCH = 5                 # 一次請大腦寫幾個檔
SAMPLE_CHARS = 1200       # 每個檔送開頭幾個字
MAX_SUMMARY = 60          # 一句摘要最多幾個字（超過就截掉）


class SummaryStore:
    def __init__(self, cache_dir: Path | None):
        self.path = (cache_dir / "summaries.json") if cache_dir else None
        self.files: dict[str, dict] = {}
        self._lock = threading.Lock()
        self.load()

    def load(self) -> None:
        if not self.path or not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if data.get("v") == STORE_VERSION:
                self.files = dict(data.get("files", {}))
        except Exception as e:
            log.warning("摘要檔讀不了：%s", e)

    def save(self) -> None:
        if not self.path:
            return
        with self._lock:
            data = {"v": STORE_VERSION, "files": dict(self.files)}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)
        except Exception as e:
            log.warning("摘要檔存不了：%s", e)

    def get(self, path: str, sig: str) -> str | None:
        with self._lock:
            e = self.files.get(path)
        if e and e.get("sig") == sig:
            return e.get("text", "")
        return None

    def put(self, path: str, sig: str, text: str, model: str = "") -> None:
        with self._lock:
            self.files[path] = {"sig": sig, "text": text, "model": model}

    def clear(self) -> None:
        with self._lock:
            self.files = {}
        self.save()


def pending(kb, store: SummaryStore) -> list:
    """還沒有摘要、或檔案改過的檔（照目錄順序：文件和筆記先、程式碼、表格最後）。"""
    with kb._lock:
        infos = list(kb.files.values())
    return [i for i in infos if store.get(i.file, i.sig) is None]


def batch_prompt(items: list[tuple[str, str]]) -> str:
    """items：[(檔名或相對路徑, 開頭內容)]。"""
    n = len(items)
    lines = ["這次不用照上面的回覆格式。",
             f"下面是講者資料夾裡的 {n} 個檔（路徑和開頭內容）。請替每個檔寫一句繁體中文摘要，"
             "說這個檔在講什麼、裡面有哪些重點，40 字以內。只根據給你的內容，不要編造；看不出來就寫「內容太少，看不出主題」。",
             f"只輸出 {n} 行，每行格式「編號｜摘要」，例如「1｜…」。不要輸出其他任何文字。", ""]
    for i, (name, text) in enumerate(items, start=1):
        body = " ".join(text.split())[:SAMPLE_CHARS] or "（沒有文字內容）"
        lines.append(f"[{i}] {name}")
        lines.append(f"開頭內容：{body}")
        lines.append("")
    return "\n".join(lines)


_LINE = re.compile(r"^\s*\[?(\d{1,2})\]?\s*[｜|:：.、)\]]\s*(.+?)\s*$")


def parse_batch(text: str, n: int) -> dict[int, str]:
    out: dict[int, str] = {}
    for ln in text.splitlines():
        m = _LINE.match(ln.strip().lstrip("-*• "))
        if not m:
            continue
        k = int(m.group(1))
        if 1 <= k <= n and k not in out:
            s = m.group(2).strip().strip("「」\"'")
            if s:
                out[k] = s[:MAX_SUMMARY]
    return out


class BrainError(RuntimeError):
    pass


def ask(brain, prompt: str, cancel: threading.Event) -> str:
    """請大腦回一段純文字（跟挑關鍵詞同一招：prompt_override）。"""
    from .brain import BrainRequest
    got: list[str] = []
    errs: list[str] = []

    def on_event(kind, data):
        if kind == "text" and isinstance(data, str):
            got.append(data)
        elif kind == "error":
            errs.append(str(data))

    brain.generate(BrainRequest("（替資料夾的檔寫摘要）", prompt_override=prompt), on_event, cancel)
    if errs:
        raise BrainError(errs[0])
    return "".join(got)


def summarize(kb, store: SummaryStore, brain, items: list, cancel: threading.Event,
              progress=None, model: str = "") -> tuple[int, str]:
    """替 items（kb.FileInfo）寫摘要。回傳 (寫好幾個, 錯誤訊息或空字串)。
    大腦回錯就停下來（不標記，下次再補）；大腦有回、但漏了某個檔，那個檔記成空摘要，免得一直重送。"""
    done = 0
    bad = 0
    for start in range(0, len(items), BATCH):
        if cancel.is_set():
            break
        group = items[start:start + BATCH]
        pairs = [(i.rel, kb.file_sample(i.file, SAMPLE_CHARS)) for i in group]
        try:
            text = ask(brain, batch_prompt(pairs), cancel)
        except Exception as e:
            log.warning("AI 摘要停下來：%s", e)
            store.save()
            return done, str(e)
        if cancel.is_set():
            break
        got = parse_batch(text, len(group))
        if not got:
            log.info("這批沒有看得懂的摘要：%r", text[:200])
            bad += 1
            if bad >= 2:
                store.save()
                return done, "大腦沒照格式回摘要，先停下來"
            continue
        for k, info in enumerate(group, start=1):
            store.put(info.file, info.sig, got.get(k, ""), model)
            done += 1 if got.get(k) else 0
        store.save()
        if progress:
            progress(min(start + BATCH, len(items)), len(items))
    store.save()
    if bad and not done and not cancel.is_set():
        return 0, "大腦沒照格式回摘要，先停下來"
    return done, ""
