"""讀本機的簡報檔：.pptx（例如從 Google 簡報下載的那份）、.pdf、.docx。

.pptx 用 python-pptx，有每頁文字、備忘稿、圖形位置（框可以對齊圖形）。
.pdf 一頁算一頁，只有文字、沒有圖形位置。
.docx 依標題分成幾段，當成「第 1 段、第 2 段…」。
都不需要安裝 PowerPoint／Word。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

Rect = tuple[float, float, float, float]


@dataclass
class ShapeInfo:
    name: str
    kind: str          # text / picture / table / chart / group / other
    text: str
    rect: Rect         # 0~1，相對於投影片


@dataclass
class SlideInfo:
    index: int         # 從 1 開始
    title: str
    shapes: list[ShapeInfo] = field(default_factory=list)
    notes: str = ""
    body: str = ""     # PDF／Word 沒有圖形位置，整頁（整段）文字放這裡

    def text_for_prompt(self, max_chars: int = 1500, unit: str = "頁") -> str:
        lines = [f"第 {self.index} {unit}：{self.title or '（無標題）'}"]
        for sh in self.shapes:
            x, y, w, h = sh.rect
            pos = f"位置 x{x:.2f} y{y:.2f} 寬{w:.2f} 高{h:.2f}"
            body = sh.text.replace("\n", " / ")[:300] if sh.text else ""
            label = {"picture": "圖片", "table": "表格", "chart": "圖表", "group": "群組"}.get(sh.kind, "文字框")
            lines.append(f"- [{label}] {pos} {body}".rstrip())
        if self.body:
            lines.append(self.body[:1200])
        if self.notes:
            lines.append(f"  備忘稿：{self.notes[:600]}")
        out = "\n".join(lines)
        return out[:max_chars]


@dataclass
class Deck:
    path: str
    width: int
    height: int
    slides: list[SlideInfo]
    kind: str = "pptx"     # pptx / pdf / docx

    @property
    def aspect(self) -> float:
        return self.width / self.height if self.height else 16 / 9

    @property
    def has_layout(self) -> bool:
        """有沒有頁面比例可用；Word 沒有，畫框時改用螢幕比例。"""
        return self.kind != "docx" and self.height > 0

    @property
    def unit(self) -> str:
        return {"pdf": "頁", "docx": "段"}.get(self.kind, "頁")

    def slide(self, index: int | None) -> SlideInfo | None:
        if index is None:
            return None
        if 1 <= index <= len(self.slides):
            return self.slides[index - 1]
        return None

    def text_for_prompt(self, max_chars: int = 60000) -> str:
        parts = [s.text_for_prompt(unit=self.unit) for s in self.slides]
        out = "\n\n".join(parts)
        return out[:max_chars]


def _shape_text(shape) -> str:
    try:
        if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
            return shape.text_frame.text.strip()
        if getattr(shape, "has_table", False) and shape.has_table:
            rows = []
            for r in shape.table.rows:
                rows.append(" | ".join(c.text.strip() for c in r.cells))
            return "\n".join(rows)
        if getattr(shape, "shape_type", None) is not None and int(shape.shape_type) == 6:  # GROUP
            return " ".join(_shape_text(s) for s in shape.shapes).strip()
    except Exception:
        return ""
    return ""


def _kind(shape) -> str:
    try:
        st = int(shape.shape_type) if shape.shape_type is not None else -1
    except Exception:
        st = -1
    if st == 13:
        return "picture"
    if st == 6:
        return "group"
    if getattr(shape, "has_table", False) and shape.has_table:
        return "table"
    if getattr(shape, "has_chart", False) and shape.has_chart:
        return "chart"
    if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
        return "text"
    return "other"


def load_deck(path: str | Path) -> Deck:
    """依副檔名讀 .pptx／.pdf／.docx。其他格式丟出中文錯誤。"""
    p = Path(path)
    suf = p.suffix.lower()
    if suf == ".pptx":
        return load_pptx(p)
    if suf == ".pdf":
        from .documents import pdf_units
        units, aspect = pdf_units(p)
        slides = [SlideInfo(index=i, title=u.title, body=u.text) for i, u in enumerate(units, start=1)]
        W, H = (int(round(aspect * 1000)), 1000) if aspect > 0 else (0, 0)
        return Deck(path=str(p), width=W, height=H, slides=slides, kind="pdf")
    if suf == ".docx":
        from .documents import docx_units
        units = docx_units(p)
        slides = [SlideInfo(index=i, title=u.title or (u.text.splitlines()[0][:60] if u.text else ""),
                            body=u.text) for i, u in enumerate(units, start=1)]
        return Deck(path=str(p), width=0, height=0, slides=slides, kind="docx")
    if suf == ".ppt":
        raise RuntimeError("舊版 .ppt 讀不了：請在 PowerPoint 另存成 .pptx，或匯出成 PDF。")
    raise RuntimeError(f"不支援這種檔案：{p.suffix or '（沒有副檔名）'}。可以用 .pptx、.pdf、.docx。")


def load_pptx(path: str | Path) -> Deck:
    from pptx import Presentation  # 延後載入，沒裝也不影響其他功能

    prs = Presentation(str(path))
    W, H = int(prs.slide_width), int(prs.slide_height)
    slides: list[SlideInfo] = []
    for i, slide in enumerate(prs.slides, start=1):
        title = ""
        try:
            if slide.shapes.title is not None:
                title = slide.shapes.title.text.strip()
        except Exception:
            title = ""
        shapes: list[ShapeInfo] = []
        for sh in slide.shapes:
            if sh.left is None or sh.top is None or sh.width is None or sh.height is None:
                continue
            rect = (sh.left / W, sh.top / H, sh.width / W, sh.height / H)
            shapes.append(ShapeInfo(name=sh.name or "", kind=_kind(sh), text=_shape_text(sh), rect=rect))
        if not title:  # 沒有標題版面配置時（Google 簡報常見）：取最上面那段文字
            texts = sorted((sh for sh in shapes if sh.text), key=lambda sh: (sh.rect[1], sh.rect[0]))
            if texts:
                title = texts[0].text.splitlines()[0][:80]
        notes = ""
        try:
            if slide.has_notes_slide:
                notes = slide.notes_slide.notes_text_frame.text.strip()
        except Exception:
            notes = ""
        slides.append(SlideInfo(index=i, title=title, shapes=shapes, notes=notes))
    return Deck(path=str(path), width=W, height=H, slides=slides)


_TERM_LATIN = re.compile(r"[A-Za-z][A-Za-z0-9+_.-]*[A-Za-z0-9+]|[A-Za-z]{2,}")
_TERM_SPLIT = re.compile(r"[\s，。、：:；;（）()「」【】\[\]/|,.!?！？~\-–—]+")
_COMMON_EN = {"the", "and", "for", "with", "from", "this", "that", "are", "was", "you", "your", "our", "not",
              "but", "can", "all", "has", "have", "will", "into", "per", "via", "fig", "figure", "page", "slide",
              "table", "note", "notes", "etc"}


def deck_terms(deck: "Deck | None", max_chars: int = 160) -> str:
    """從簡報抓「可能被聽錯的詞」給語音辨識參考：英文縮寫和術語（照出現次數排），加上短的中文標題。"""
    if deck is None:
        return ""
    from collections import Counter
    latin: Counter = Counter()
    first: dict[str, str] = {}
    titles: list[str] = []
    for s in deck.slides:
        texts = [s.title] + [sh.text for sh in s.shapes if sh.text] + [s.body, s.notes]
        for t in texts:
            for m in _TERM_LATIN.findall(t or ""):
                m = m.strip(".-_")
                key = m.lower()
                if len(m) < 2 or key in _COMMON_EN or m.replace(".", "").isdigit():
                    continue
                latin[key] += 1
                first.setdefault(key, m)
        for piece in _TERM_SPLIT.split(s.title or ""):
            piece = piece.strip()
            if 2 <= len(piece) <= 10 and re.search(r"[\u4e00-\u9fff]", piece) and piece not in titles:
                titles.append(piece)
    words: list[str] = []
    for key, _n in sorted(latin.items(), key=lambda kv: (-kv[1], kv[0])):
        words.append(first[key])
    out, used = [], 0
    # 英文術語和中文標題交錯放，兩種都有機會進去
    merged = []
    for i in range(max(len(words), len(titles))):
        if i < len(words):
            merged.append(words[i])
        if i < len(titles):
            merged.append(titles[i])
    for w in merged:
        if used + len(w) + 2 > max_chars:
            continue
        out.append(w)
        used += len(w) + 2
    return ", ".join(out)

