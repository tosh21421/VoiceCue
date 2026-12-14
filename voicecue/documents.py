"""把各種檔案拆成「一段一段的文字」：簡報一張一段、PDF 一頁一段、Word 依標題分段、純文字依空行分段、
Jupyter 筆記本（.ipynb）幾格一段。

給兩個地方用：
- 讀進來當「這次的簡報」（deck.load_deck）
- 指定資料夾的搜尋索引（kb.py）

PDF 用 pypdf、Word 用 python-docx（安裝時選「讀 PDF 和 Word」才有）；沒裝的話會丟出中文說明的錯誤。
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

DECK_SUFFIXES = (".pptx", ".pdf", ".docx")
TEXT_SUFFIXES = (".txt", ".md", ".markdown", ".csv", ".py")
NOTEBOOK_SUFFIXES = (".ipynb",)
KB_SUFFIXES = DECK_SUFFIXES + TEXT_SUFFIXES + NOTEBOOK_SUFFIXES


class MissingPackage(RuntimeError):
    pass


@dataclass
class Unit:
    label: str      # 例如「第 3 頁」「第 2 張」「段落 4」「1. 系統架構」
    title: str
    text: str


def _need(mod: str, what: str):
    try:
        return __import__(mod)
    except ImportError as e:
        raise MissingPackage(f"還沒裝讀 {what} 的套件：請到資料夾裡雙擊 setup-again.bat，"
                             f"在「讀 PDF 和 Word」那一步按 Y。") from e


def pptx_units(path: Path) -> list[Unit]:
    from .deck import load_pptx
    d = load_pptx(path)
    out = []
    for s in d.slides:
        parts = [s.title] + [sh.text for sh in s.shapes if sh.text and sh.text != s.title]
        if s.notes:
            parts.append("備忘稿：" + s.notes)
        out.append(Unit(f"第 {s.index} 張", s.title, "\n".join(p for p in parts if p)))
    return out


def pdf_units(path: Path) -> tuple[list[Unit], float]:
    """回傳 (每頁一段, 第一頁寬高比)。"""
    _need("pypdf", "PDF")
    from pypdf import PdfReader
    reader = PdfReader(str(path))
    if reader.is_encrypted:
        try:
            reader.decrypt("")
        except Exception as e:
            raise RuntimeError("這個 PDF 有密碼保護，讀不到內容。") from e
    aspect = 0.0
    out = []
    for i, page in enumerate(reader.pages, start=1):
        if i == 1:
            try:
                w, h = float(page.mediabox.width), float(page.mediabox.height)
                if int(page.get("/Rotate", 0) or 0) % 180 == 90:
                    w, h = h, w
                aspect = w / h if h else 0.0
            except Exception:
                aspect = 0.0
        try:
            text = (page.extract_text() or "").strip()
        except Exception:
            text = ""
        title = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")[:80]
        out.append(Unit(f"第 {i} 頁", title, text))
    return out, aspect


def docx_units(path: Path, max_chars: int = 1800) -> list[Unit]:
    """依「標題」樣式分段；沒有標題的長文件就每約 1800 字切一段。表格內容也收進來。"""
    _need("docx", "Word")
    import docx
    doc = docx.Document(str(path))
    units: list[Unit] = []
    cur_title, buf, n = "", [], 0

    def flush():
        nonlocal buf, n
        text = "\n".join(buf).strip()
        if text or cur_title:
            n += 1
            units.append(Unit(f"第 {n} 節" + (f"「{cur_title[:30]}」" if cur_title else ""), cur_title,
                              (cur_title + "\n" + text).strip() if cur_title else text))
        buf = []

    body = doc.element.body
    for child in body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            para = docx.text.paragraph.Paragraph(child, doc)
            t = para.text.strip()
            style = (para.style.name if para.style is not None else "") or ""
            if t and (style.lower().startswith("heading") or style.startswith("標題") or style == "Title"):
                flush()
                cur_title = t
                continue
            if t:
                buf.append(t)
                if sum(len(x) for x in buf) > max_chars:
                    flush()
        elif tag == "tbl":
            table = docx.table.Table(child, doc)
            for row in table.rows:
                cells = []
                for c in row.cells:
                    ct = c.text.strip()
                    if ct and (not cells or cells[-1] != ct):   # 合併儲存格會重複出現
                        cells.append(ct)
                if cells:
                    buf.append(" | ".join(cells))
    flush()
    return units


def text_units(path: Path, max_chars: int = 1800) -> list[Unit]:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp950", "utf-16"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode("utf-8", "replace")
    units, buf, n = [], [], 0
    for para in text.replace("\r\n", "\n").split("\n\n"):
        para = para.strip()
        if not para:
            continue
        buf.append(para)
        if sum(len(x) for x in buf) > max_chars:
            n += 1
            units.append(Unit(f"段落 {n}", buf[0].splitlines()[0][:60], "\n\n".join(buf)))
            buf = []
    if buf:
        n += 1
        units.append(Unit(f"段落 {n}", buf[0].splitlines()[0][:60], "\n\n".join(buf)))
    return units


def _cell_text(src) -> str:
    if isinstance(src, list):
        return "".join(str(x) for x in src)
    return str(src or "")


def _output_text(outputs, limit: int = 300) -> str:
    """只收短的文字輸出（print 的結果、表格的純文字），圖片和很長的輸出不收。"""
    parts = []
    for o in outputs or []:
        if not isinstance(o, dict):
            continue
        if o.get("output_type") == "stream":
            t = _cell_text(o.get("text"))
        else:
            data = o.get("data") or {}
            t = _cell_text(data.get("text/plain") or o.get("text") or "")
        t = t.strip()
        if t:
            parts.append(t[:limit] + ("…" if len(t) > limit else ""))
    return "\n".join(parts)


def ipynb_units(path: Path, max_chars: int = 1800) -> list[Unit]:
    """Jupyter 筆記本：說明格、程式碼格、短的文字輸出都收；每約 1800 字一段，標籤寫第幾格。"""
    import json
    nb = json.loads(path.read_bytes().decode("utf-8-sig"))
    cells = nb.get("cells")
    if cells is None:                       # 很舊的 nbformat 3
        cells = [c for ws in nb.get("worksheets", []) for c in ws.get("cells", [])]
    units: list[Unit] = []
    buf: list[str] = []
    first = last = 0
    title = ""

    def flush():
        nonlocal buf, title
        if buf:
            label = f"第 {first} 格" if first == last else f"第 {first}–{last} 格"
            units.append(Unit(label, title, "\n\n".join(buf)))
        buf, title = [], ""

    for i, c in enumerate(cells, start=1):
        kind = c.get("cell_type", "")
        src = _cell_text(c.get("source", c.get("input", ""))).strip()
        if kind == "markdown" and src:
            if buf and src.lstrip().startswith("#"):
                flush()                     # 新的標題就開新的一段
            piece = src
        elif kind == "code":
            out = _output_text(c.get("outputs"))
            piece = ("程式碼：\n" + src if src else "") + ("\n輸出：\n" + out if out else "")
            piece = piece.strip()
        else:
            piece = src
        if not piece:
            continue
        if not buf:
            first = i
            title = next((ln.lstrip("# ").strip() for ln in src.splitlines() if ln.strip()), "")[:60]
        buf.append(piece)
        last = i
        if sum(len(x) for x in buf) > max_chars:
            flush()
    flush()
    return units


def extract_units(path: str | Path) -> list[Unit]:
    p = Path(path)
    suf = p.suffix.lower()
    if suf == ".pptx":
        return pptx_units(p)
    if suf == ".pdf":
        return pdf_units(p)[0]
    if suf == ".docx":
        return docx_units(p)
    if suf in TEXT_SUFFIXES:
        return text_units(p)
    if suf in NOTEBOOK_SUFFIXES:
        return ipynb_units(p)
    raise RuntimeError(f"不支援這種檔案：{p.suffix}（可以用 .pptx、.pdf、.docx、.txt、.md、.ipynb、.py）")
