"""從一句話裡抓出「哪一塊」：方位詞 → 九宮格的區域（不經過模型，所以很快）。

座標一律用 0~1 的比例（相對於投影片畫面）：(x, y, w, h)。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# 簡體 → 繁體（只轉這裡會用到的字）
_S2T = str.maketrans({
    "边": "邊", "侧": "側", "间": "間", "块": "塊", "图": "圖", "这": "這", "页": "頁",
    "点": "點", "补": "補", "张": "張", "头": "頭", "顶": "頂", "区": "區", "块": "塊",
    "条": "條", "处": "處", "个": "個", "里": "裡", "后": "後", "广": "廣",
})

THIRD = 1.0 / 3.0


@dataclass
class Region:
    rect: tuple[float, float, float, float]  # x, y, w, h（0~1）
    label: str                                 # 例如「右上」


def _cell(col: int, row: int) -> tuple[float, float, float, float]:
    return (col * THIRD, row * THIRD, THIRD, THIRD)


def _band_row(row: int) -> tuple[float, float, float, float]:
    return (0.0, row * THIRD, 1.0, THIRD)


def _band_col(col: int) -> tuple[float, float, float, float]:
    return (col * THIRD, 0.0, THIRD, 1.0)


# 順序重要：先比對兩個方位的組合，再比對單一方位。
_PATTERNS: list[tuple[str, str, tuple[float, float, float, float]]] = [
    (r"右上|右邊上|上右|top[\s-]*right|upper[\s-]*right", "右上", _cell(2, 0)),
    (r"左上|左邊上|上左|top[\s-]*left|upper[\s-]*left", "左上", _cell(0, 0)),
    (r"右下|右邊下|下右|bottom[\s-]*right|lower[\s-]*right", "右下", _cell(2, 2)),
    (r"左下|左邊下|下左|bottom[\s-]*left|lower[\s-]*left", "左下", _cell(0, 2)),
    (r"中上|上中|正上|top[\s-]*(center|middle)", "中上", _cell(1, 0)),
    (r"中下|下中|正下|bottom[\s-]*(center|middle)", "中下", _cell(1, 2)),
    (r"左中|中左", "左中", _cell(0, 1)),
    (r"右中|中右", "右中", _cell(2, 1)),
    (r"正中間|正中央|中間|中央|中心|正中|\bcenter\b|\bmiddle\b", "中間", _cell(1, 1)),
    (r"上面|上方|上半|上排|最上|頂部|頂端|\btop\b", "上方", _band_row(0)),
    (r"下面|下方|下半|下排|最下|底部|底下|\bbottom\b", "下方", _band_row(2)),
    (r"左邊|左側|左方|左半|左手|最左|\bleft\b", "左邊", _band_col(0)),
    (r"右邊|右側|右方|右半|右手|最右|\bright\b", "右邊", _band_col(2)),
]
_COMPILED = [(re.compile(p, re.IGNORECASE), label, rect) for p, label, rect in _PATTERNS]


def normalize(text: str) -> str:
    return (text or "").translate(_S2T)


def parse_region(text: str) -> Region | None:
    """抓第一個出現的方位詞；沒有方位詞就回傳 None。"""
    t = normalize(text)
    best: tuple[int, int, str, tuple] | None = None
    for i, (rx, label, rect) in enumerate(_COMPILED):
        m = rx.search(t)
        if not m:
            continue
        # 組合方位優先（i 越小越優先），同一優先度看誰先出現
        key = (i, m.start())
        if best is None or key < best[:2]:
            best = (i, m.start(), label, rect)
    if best is None:
        return None
    return Region(rect=best[3], label=best[2])


_CN_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "兩": 2, "两": 2, "三": 3, "四": 4, "五": 5,
              "六": 6, "七": 7, "八": 8, "九": 9}


def _cn_to_int(s: str) -> int | None:
    s = s.strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    if s == "十":
        return 10
    if "十" in s:
        a, _, b = s.partition("十")
        tens = _CN_DIGITS.get(a, 1) if a else 1
        ones = _CN_DIGITS.get(b, 0) if b else 0
        if (a and a not in _CN_DIGITS) or (b and b not in _CN_DIGITS):
            return None
        return tens * 10 + ones
    if len(s) == 1 and s in _CN_DIGITS:
        return _CN_DIGITS[s]
    return None


_PAGE_RX = re.compile(r"第\s*([0-9]+|[零〇一二兩两三四五六七八九十]+)\s*(頁|張|頁投影片|slide)", re.IGNORECASE)
_PAGE_EN = re.compile(r"(?:slide|page)\s*([0-9]+)", re.IGNORECASE)


def parse_page(text: str) -> int | None:
    """「第三頁」「第 12 頁」「slide 4」→ 頁碼（從 1 開始）。"""
    t = normalize(text)
    m = _PAGE_RX.search(t)
    if m:
        return _cn_to_int(m.group(1))
    m = _PAGE_EN.search(t)
    if m:
        return int(m.group(1))
    return None
