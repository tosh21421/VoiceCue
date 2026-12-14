"""回覆風格：條列（重點一條一條）或口語（像講者自己在說的一兩段話）。

設定裡選「自動」時看你說的話決定；你在話裡明講（「用口語」「條列給我」）永遠優先於設定。
"""
from __future__ import annotations

STYLES = ("bullets", "spoken")

# 話裡出現這些詞 → 口語
SPOKEN_WORDS = ("口語", "白話", "總結", "摘要", "簡單說", "簡單講", "簡單講一下", "講一下", "說一下", "一段話",
                "用講的", "用說的", "講給我聽", "說給我聽", "解釋給我聽", "聊一下", "介紹一下", "講解一下",
                "大概在講什麼", "在講什麼", "在說什麼")
# 話裡出現這些詞 → 條列（比口語優先，例如「總結成三點」）
BULLET_WORDS = ("條列", "列點", "列出", "列一下", "重點整理", "整理重點", "幾點", "三點", "五點", "分點")


def from_words(transcript: str) -> str | None:
    t = (transcript or "").replace(" ", "")
    if any(w in t for w in BULLET_WORDS):
        return "bullets"
    if any(w in t for w in SPOKEN_WORDS):
        return "spoken"
    return None


def resolve(setting: str, transcript: str) -> str:
    """setting：auto / bullets / spoken。回傳這一次要用的 bullets 或 spoken。"""
    said = from_words(transcript)
    if said:
        return said
    return setting if setting in STYLES else "bullets"


def clean_note(note: str, limit: int = 300) -> str:
    """自訂說話方式：去掉多餘空白、限制長度（太長會拖慢回覆）。"""
    return " ".join((note or "").split())[:limit]
