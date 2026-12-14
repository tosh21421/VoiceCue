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
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

from .config import APP_DIR

log = logging.getLogger(__name__)

SKILLS_DIR = APP_DIR / "skills"
MAX_FILE_BYTES = 64 * 1024
MAX_BODY_CHARS = 2000
NO_SKILL_WORDS = ("不用技能", "不要技能", "別用技能", "不套技能", "關掉技能")
STYLES = ("bullets", "spoken")


@dataclass
class Skill:
    name: str
    description: str = ""
    triggers: list = field(default_factory=list)
    style: str = ""
    body: str = ""
    path: str = ""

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
    if not triggers:
        triggers = [name]
    style = meta.get("style", "")
    style = style.strip().lower() if isinstance(style, str) else ""
    if style not in STYLES:
        style = ""
    desc = meta.get("description", "")
    desc = desc if isinstance(desc, str) else ""
    return Skill(name=name.strip(), description=desc.strip(), triggers=triggers, style=style,
                 body=body.strip(), path=path)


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


def load_skills(folder: Path | None = None) -> tuple[list, list]:
    """回傳 (技能清單, 讀不了的說明)。資料夾不存在就回空的。"""
    folder = Path(folder or SKILLS_DIR)
    skills, problems = [], []
    if not folder.is_dir():
        return skills, problems
    seen = set()
    for f, fallback in _candidates(folder):
        try:
            if f.stat().st_size > MAX_FILE_BYTES:
                problems.append(f"{f.name}：檔案太大（超過 64 KB），沒有讀")
                continue
            text = f.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            problems.append(f"{f.parent.name if f.name == 'SKILL.md' else f.name}：不是 UTF-8 編碼，請用 UTF-8 存檔")
            continue
        except OSError as e:
            problems.append(f"{f.name}：讀不了（{e}）")
            continue
        sk = parse_skill_text(text, fallback, str(f))
        if not sk.body:
            problems.append(f"{sk.name}：內容是空的，沒有讀")
            continue
        if sk.name in seen:
            problems.append(f"{sk.name}：名字重複，只用第一個")
            continue
        seen.add(sk.name)
        skills.append(sk)
    return skills, problems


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
