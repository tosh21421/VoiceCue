"""技能資料夾：每個技能是一份 Markdown，跟著問題一起送給大腦。

放法（兩種都可以，格式跟 Claude Code 的 SKILL.md 相同）：
  skills/口語解說/SKILL.md
  skills/數字重點.md

檔案開頭可以有 YAML 前言（只認下面幾個欄位，其他欄位會被忽略）：
  ---
  name: 口語解說                     # 沒寫就用資料夾名或檔名
  description: 一句話說明這個技能做什麼
  triggers: [口語解說, 解說模式]       # 說出其中一個詞就套用；沒寫就用 name
  style: spoken                      # 可省略；spoken（口語）或 bullets（條列）
  ---
  以下是要大腦照做的內容……

資料夾或檔名以「_」或「.」開頭的不會讀（例如 _範本）。

接口（1.0.1）：
  - 除了程式裡的 skills/，設定裡可以再加幾個「其他技能資料夾」（例如團隊共用資料夾、
    Claude Code 的 ~/.claude/skills），程式直接讀，不搬檔。同名時程式自己的 skills/ 優先。
  - import_skills() 把別人給的技能（資料夾、整包資料夾、.zip、單一 .md）複製進 skills/，
    只複製 Markdown 檔，不複製也不執行程式或指令檔。
  - check_report() 給 `python -m voicecue --check-skills` 用：列出讀得到的技能和問題。
"""
from __future__ import annotations

import logging
import shutil
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from .config import APP_DIR

log = logging.getLogger(__name__)

SKILLS_DIR = APP_DIR / "skills"
MAX_FILE_BYTES = 64 * 1024
MAX_BODY_CHARS = 2000
NO_SKILL_WORDS = ("不用技能", "不要技能", "別用技能", "不套技能", "關掉技能")
STYLES = ("bullets", "spoken")
IMPORT_MAX_FILES = 200
IMPORT_MAX_TOTAL = 2 * 1024 * 1024


@dataclass
class Skill:
    name: str
    description: str = ""
    triggers: list = field(default_factory=list)
    style: str = ""
    body: str = ""
    path: str = ""
    source: str = ""          # 從哪個資料夾讀到的
    auto_triggers: bool = False  # 檔案沒寫 triggers，用名字代替

    def prompt_text(self) -> str:
        body = self.body.strip()
        if len(body) > MAX_BODY_CHARS:
            body = body[:MAX_BODY_CHARS] + "……（技能內容太長，後面省略）"
        return body


def _parse_list(value: str) -> list:
    v = value.strip()
    if v.startswith("[") and v.endswith("]"):
        v = v[1:-1]
    parts = [p.strip().strip('"').strip("'") for p in v.replace("，", ",").replace("、", ",").split(",")]
    return [p for p in parts if p]


def parse_skill_text(text: str, fallback_name: str, path: str = "") -> Skill:
    """拆開前言和內容。前言只做簡單的 key: value 和清單，不需要另外裝 YAML 套件。"""
    meta: dict = {}
    text = text.lstrip("\ufeff")
    body = text
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":
        end = None
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                end = i
                break
        if end is not None:
            key = None
            for raw in lines[1:end]:
                if not raw.strip() or raw.lstrip().startswith("#"):
                    continue
                if raw.lstrip().startswith("- ") and key:
                    item = raw.lstrip()[2:].strip().strip('"').strip("'")
                    if item:
                        meta.setdefault(key, [])
                        if isinstance(meta[key], list):
                            meta[key].append(item)
                    continue
                if ":" in raw:
                    k, v = raw.split(":", 1)
                    key = k.strip().lower()
                    v = v.split(" #", 1)[0].strip()
                    meta[key] = v.strip('"').strip("'") if v else []
            body = "\n".join(lines[end + 1:])
    name = meta.get("name") if isinstance(meta.get("name"), str) and meta.get("name") else fallback_name
    triggers = meta.get("triggers", [])
    if isinstance(triggers, str):
        triggers = _parse_list(triggers)
    triggers = [t for t in (str(x).strip() for x in triggers) if t]
    auto = not triggers
    if auto:
        triggers = [name]
    style = meta.get("style", "")
    style = style.strip().lower() if isinstance(style, str) else ""
    if style not in STYLES:
        style = ""
    desc = meta.get("description", "")
    desc = desc if isinstance(desc, str) else ""
    return Skill(name=name.strip(), description=desc.strip(), triggers=triggers, style=style,
                 body=body.strip(), path=path, auto_triggers=auto)


def _candidates(folder: Path):
    for p in sorted(folder.iterdir(), key=lambda x: x.name):
        if p.name.startswith(("_", ".")):
            continue
        if p.is_dir():
            f = p / "SKILL.md"
            if f.is_file():
                yield f, p.name
        elif p.is_file() and p.suffix.lower() == ".md" and p.name.upper() != "README.MD":
            yield p, p.stem


def _load_one(folder: Path, skills: list, problems: list, seen: set, label: str = "") -> None:
    pre = f"[{label}] " if label else ""
    for f, fallback in _candidates(folder):
        try:
            if f.stat().st_size > MAX_FILE_BYTES:
                problems.append(f"{pre}{f.name}：檔案太大（超過 64 KB），沒有讀")
                continue
            text = f.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            problems.append(f"{pre}{f.parent.name if f.name == 'SKILL.md' else f.name}：不是 UTF-8 編碼，請用 UTF-8 存檔")
            continue
        except OSError as e:
            problems.append(f"{pre}{f.name}：讀不了（{e}）")
            continue
        sk = parse_skill_text(text, fallback, str(f))
        sk.source = str(folder)
        if not sk.body:
            problems.append(f"{pre}{sk.name}：內容是空的，沒有讀")
            continue
        if sk.name in seen:
            problems.append(f"{pre}{sk.name}：名字重複，只用第一個")
            continue
        seen.add(sk.name)
        skills.append(sk)


def load_skills(folder: Path | None = None, extra=()) -> tuple[list, list]:
    """回傳 (技能清單, 讀不了的說明)。先讀程式的 skills/，再讀設定裡的其他技能資料夾。資料夾不存在就跳過。"""
    folder = Path(folder or SKILLS_DIR)
    skills, problems, seen = [], [], set()
    if folder.is_dir():
        _load_one(folder, skills, problems, seen)
    for d in extra or ():
        p = Path(str(d)).expanduser()
        if not str(d).strip():
            continue
        if not p.is_dir():
            problems.append(f"[{p.name or d}] 找不到這個技能資料夾")
            continue
        try:
            if p.resolve() == folder.resolve():
                continue
        except OSError:
            pass
        _load_one(p, skills, problems, seen, p.name)
    return skills, problems


def _safe_rel(name: str):
    """zip 裡的路徑：拒絕絕對路徑和 ..，回傳相對路徑的各段。"""
    pp = PurePosixPath(name.replace("\\", "/"))
    if pp.is_absolute() or any(part in ("..", "") for part in pp.parts) or ":" in pp.parts[0]:
        return None
    return pp.parts


def _free_name(dest: Path, name: str) -> Path:
    target = dest / name
    n = 2
    while target.exists():
        target = dest / f"{name} ({n})"
        n += 1
    return target


def _collect_files(src: Path):
    """資料夾或 zip 裡的 Markdown 檔：回傳 [(相對路徑各段, 讀檔函式)]。"""
    items = []
    if src.is_dir():
        for f in sorted(src.rglob("*")):
            if f.is_file() and f.suffix.lower() == ".md" and not any(x.startswith(".") for x in f.relative_to(src).parts):
                items.append((f.relative_to(src).parts, f.stat().st_size, f.read_bytes))
    else:
        zf = zipfile.ZipFile(src)
        for info in zf.infolist():
            if info.is_dir() or not info.filename.lower().endswith(".md"):
                continue
            parts = _safe_rel(info.filename)
            if parts is None or any(x.startswith(".") or x == "__MACOSX" for x in parts):
                continue
            items.append((parts, info.file_size, (lambda i=info: zf.read(i))))
    return items


def import_skills(src, dest: Path | None = None) -> tuple[list, list]:
    """把別人的技能複製進 skills/。src 可以是：一個技能資料夾（裡面有 SKILL.md）、
    裝了好幾個技能資料夾的資料夾、.zip、或單一 .md。只複製 .md 檔；同名就加 (2)。
    回傳 (匯入的技能名字, 問題說明)。"""
    src = Path(str(src).strip().strip('"'))
    dest = Path(dest or SKILLS_DIR)
    names, problems = [], []
    if not src.exists():
        return names, [f"{src}：找不到"]
    dest.mkdir(parents=True, exist_ok=True)
    if src.is_file() and src.suffix.lower() == ".md":
        if src.stat().st_size > MAX_FILE_BYTES:
            return names, [f"{src.name}：檔案太大（超過 64 KB）"]
        stem = src.parent.name if src.name.upper() == "SKILL.MD" else src.stem
        target = _free_name(dest, stem)
        target.mkdir()
        shutil.copyfile(src, target / "SKILL.md")
        names.append(parse_skill_text(src.read_text(encoding="utf-8-sig", errors="replace"), target.name).name)
        return names, problems
    if src.is_file() and src.suffix.lower() != ".zip":
        return names, [f"{src.name}：只能匯入資料夾、.zip 或 .md"]
    try:
        items = _collect_files(src)
    except (zipfile.BadZipFile, OSError) as e:
        return names, [f"{src.name}：打不開（{e}）"]
    if len(items) > IMPORT_MAX_FILES or sum(sz for _, sz, _ in items) > IMPORT_MAX_TOTAL:
        return names, [f"{src.name}：Markdown 檔太多或太大（上限 {IMPORT_MAX_FILES} 個、2 MB），沒有匯入"]
    # 找出每個技能的根：有 SKILL.md 的那一層
    roots = sorted({parts[:-1] for parts, _, _ in items if parts[-1].upper() == "SKILL.MD"}, key=len)
    if not roots:
        return names, [f"{src.name}：裡面沒有 SKILL.md，不是技能"]
    taken = []
    for root in roots:
        if any(root[:len(t)] == t for t in taken):
            continue          # 技能裡面又包一個 SKILL.md，當成同一個技能的附檔
        taken.append(root)
        base = root[-1] if root else (src.stem if src.is_file() else src.name)
        target = _free_name(dest, base or "skill")
        for parts, size, read in items:
            if parts[:len(root)] != root:
                continue
            rel = parts[len(root):]
            if size > MAX_FILE_BYTES:
                problems.append(f"{target.name}/{'/'.join(rel)}：超過 64 KB，沒有複製")
                continue
            out = target.joinpath(*rel)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(read())
        if (target / "SKILL.md").is_file():
            sk = parse_skill_text((target / "SKILL.md").read_text(encoding="utf-8-sig", errors="replace"), target.name)
            names.append(sk.name)
            if sk.auto_triggers:
                problems.append(f"{sk.name}：沒有寫 triggers，要說出「{sk.name}」才會套用（可以在 SKILL.md 加一行 triggers）")
    return names, problems


def check_report(folder: Path | None = None, extra=()) -> str:
    """給 `python -m voicecue --check-skills [資料夾…]` 用：讀得到哪些技能、怎麼觸發、有什麼問題。"""
    found, problems = load_skills(folder, extra)
    lines = [f"讀到 {len(found)} 個技能："]
    for sk in found:
        trig = "、".join(sk.triggers) + ("（沒寫 triggers，用名字）" if sk.auto_triggers else "")
        extra_txt = f"；風格 {sk.style}" if sk.style else ""
        cut = "；內容超過 2000 字，後面不會送出" if len(sk.body) > MAX_BODY_CHARS else ""
        lines.append(f"- {sk.name}：說「{trig}」{extra_txt}{cut}")
        if sk.description:
            lines.append(f"    {sk.description}")
        lines.append(f"    檔案：{sk.path}")
    if problems:
        lines.append("問題：")
        lines += [f"- {p}" for p in problems]
    return "\n".join(lines)


def _norm(s: str) -> str:
    return "".join(s.split()).lower()


def from_words(transcript: str, skills: list):
    """從講者的話找技能：說到觸發詞就套用；好幾個都對上時取最長的詞。"""
    t = _norm(transcript)
    best, best_len = None, 0
    for sk in skills:
        for trig in sk.triggers:
            n = _norm(trig)
            if n and n in t and len(n) > best_len:
                best, best_len = sk, len(n)
    return best


def wants_none(transcript: str) -> bool:
    t = _norm(transcript)
    return any(w in t for w in NO_SKILL_WORDS)


def resolve(default_name: str, transcript: str, skills: list):
    """講者說「不用技能」→ 不用；說到觸發詞 → 那個技能；否則用設定裡的預設技能（可能沒有）。"""
    if wants_none(transcript):
        return None
    hit = from_words(transcript, skills)
    if hit:
        return hit
    if default_name:
        for sk in skills:
            if sk.name == default_name:
                return sk
    return None
