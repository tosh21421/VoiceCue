"""computer-use 模式的 Excel 加速：透過 Excel 自己的程式介面（COM）讀寫，不必一格一格點。

需要 pywin32（computer-use 模式另外問要不要裝；不裝也能用，只是改成看畫面點滑鼠）。
第一次改檔前，先用 SaveCopyAs 備份一份到 <程式資料夾>/cu-backups/。
注意：用這個介面改的東西，Excel 的 Ctrl+Z 復原不了，所以一定先備份。
"""
from __future__ import annotations

import time
from pathlib import Path

from .computer_use import ActionResult

MAX_READ_CELLS = 2000
MAX_WRITE_CELLS = 5000
PREVIEW_ROWS = 30

CHART_TYPES = {"column": 51, "bar": 57, "line": 4, "pie": 5, "scatter": -4169,
               "area": 1, "line_markers": 65, "doughnut": -4120}

# 給 Claude 看的自訂工具說明（API 和 CLI 的 MCP 共用）
TOOL_SPECS = [
    {"name": "excel_info",
     "description": "讀取目前開著的 Excel 活頁簿：檔名、工作表清單、使用中的範圍和前 30 列內容。動手前先叫這個。",
     "input_schema": {"type": "object", "properties": {
         "sheet": {"type": "string", "description": "工作表名稱；不填 = 目前這張"}}}},
    {"name": "excel_read",
     "description": "讀取一個範圍的值，例如 A1:D50。最多 2000 格。",
     "input_schema": {"type": "object", "properties": {
         "range": {"type": "string"}, "sheet": {"type": "string"}}, "required": ["range"]}},
    {"name": "excel_write",
     "description": "把二維陣列寫進範圍（從左上角那格開始）。字串以 = 開頭會當公式。第一次寫入前會自動備份檔案。",
     "input_schema": {"type": "object", "properties": {
         "range": {"type": "string", "description": "左上角那格或完整範圍，例如 F1"},
         "values": {"type": "array", "items": {"type": "array"}},
         "sheet": {"type": "string"}}, "required": ["range", "values"]}},
    {"name": "excel_sort",
     "description": "排序一個範圍。key 是要依據的欄（欄字母，例如 C）。",
     "input_schema": {"type": "object", "properties": {
         "range": {"type": "string"}, "key": {"type": "string"},
         "ascending": {"type": "boolean"}, "has_header": {"type": "boolean"},
         "sheet": {"type": "string"}}, "required": ["range", "key"]}},
    {"name": "excel_add_chart",
     "description": "用一個範圍的資料加一張圖表。chart_type：column/bar/line/line_markers/pie/scatter/area/doughnut。",
     "input_schema": {"type": "object", "properties": {
         "range": {"type": "string"}, "chart_type": {"type": "string"},
         "title": {"type": "string"},
         "anchor": {"type": "string", "description": "圖表左上角放在哪一格，例如 H2"},
         "sheet": {"type": "string"}}, "required": ["range", "chart_type"]}},
    {"name": "excel_format",
     "description": "設定格式：數字格式（例如 0.00、#,##0、0%）、粗體、底色（#RRGGBB）、自動欄寬。",
     "input_schema": {"type": "object", "properties": {
         "range": {"type": "string"}, "number_format": {"type": "string"},
         "bold": {"type": "boolean"}, "fill": {"type": "string"}, "autofit": {"type": "boolean"},
         "sheet": {"type": "string"}}, "required": ["range"]}},
]
TOOL_NAMES = {t["name"] for t in TOOL_SPECS}


def pywin32_available() -> bool:
    try:
        import win32com.client  # noqa: F401
        return True
    except Exception:
        return False


def _cell_count(values) -> int:
    return sum(len(r) if isinstance(r, (list, tuple)) else 1 for r in values)


def _norm_values(v):
    """COM 回來的是 tuple of tuple 或單一值，統一成 list of list。"""
    if v is None:
        return [[None]]
    if isinstance(v, tuple):
        return [list(r) if isinstance(r, tuple) else [r] for r in v]
    return [[v]]


def _fmt_rows(rows, limit=PREVIEW_ROWS) -> str:
    lines = []
    for r in rows[:limit]:
        lines.append("\t".join("" if c is None else str(c) for c in r))
    if len(rows) > limit:
        lines.append(f"…（還有 {len(rows) - limit} 列）")
    return "\n".join(lines)


def _hex_to_bgr(color: str) -> int:
    c = color.strip().lstrip("#")
    if len(c) != 6:
        raise ValueError("顏色要寫成 #RRGGBB")
    r, g, b = int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
    return r + (g << 8) + (b << 16)  # Excel 的顏色是 BGR


class ExcelController:
    """包裝 Excel COM。app 可以換成假的（測試用）。所有呼叫要在同一個執行緒。"""

    def __init__(self, backup_dir: Path, app=None):
        self.backup_dir = Path(backup_dir)
        self._app = app
        self.backup_path: Path | None = None
        self._com_inited = False

    # ---- 連到 Excel
    def app(self):
        if self._app is None:
            import pythoncom  # pywin32
            import win32com.client
            if not self._com_inited:
                pythoncom.CoInitialize()
                self._com_inited = True
            try:
                self._app = win32com.client.GetActiveObject("Excel.Application")
            except Exception:
                raise RuntimeError("找不到開著的 Excel。請先打開要處理的檔案。")
        return self._app

    def close(self) -> None:
        self._app = None
        if self._com_inited:
            try:
                import pythoncom
                pythoncom.CoUninitialize()
            except Exception:
                pass
            self._com_inited = False

    def _wb(self):
        wb = self.app().ActiveWorkbook
        if wb is None:
            raise RuntimeError("Excel 沒有開著的活頁簿")
        return wb

    def _ws(self, sheet: str | None):
        wb = self._wb()
        return wb.Worksheets(sheet) if sheet else wb.ActiveSheet

    def _retry(self, fn, tries: int = 6):
        """Excel 正在編輯儲存格時會拒絕呼叫（RPC_E_CALL_REJECTED），等一下再試。"""
        last = None
        for i in range(tries):
            try:
                return fn()
            except Exception as e:  # pywintypes.com_error
                last = e
                if "0x80010001" in str(e) or "-2147418111" in str(e) or "rejected" in str(e).lower():
                    time.sleep(0.5 * (i + 1))
                    continue
                raise
        raise last

    # ---- 備份
    def ensure_backup(self) -> Path:
        if self.backup_path is not None:
            return self.backup_path
        wb = self._wb()
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        name = str(wb.Name or "活頁簿")
        stem, dot, ext = name.rpartition(".")
        if not dot:
            stem, ext = name, "xlsx"
        stamp = time.strftime("%Y%m%d-%H%M%S")
        path = self.backup_dir / f"{stem}-{stamp}.{ext}"
        self._retry(lambda: wb.SaveCopyAs(str(path)))
        self.backup_path = path
        return path

    # ---- 工具
    def info(self, sheet=None) -> str:
        wb = self._wb()
        ws = self._ws(sheet)
        names = [wb.Worksheets(i + 1).Name for i in range(wb.Worksheets.Count)]
        used = ws.UsedRange
        rows = _norm_values(self._retry(lambda: used.Value))
        return (f"活頁簿：{wb.FullName}\n工作表：{', '.join(names)}\n目前工作表：{ws.Name}\n"
                f"使用中範圍：{used.Address.replace('$', '')}（{used.Rows.Count} 列 × {used.Columns.Count} 欄）\n"
                f"前 {min(PREVIEW_ROWS, len(rows))} 列（Tab 分隔）：\n{_fmt_rows(rows)}")

    def read(self, rng: str, sheet=None) -> str:
        ws = self._ws(sheet)
        r = ws.Range(rng)
        if r.Count > MAX_READ_CELLS:
            raise ValueError(f"範圍太大（{r.Count} 格），一次最多讀 {MAX_READ_CELLS} 格，請分段")
        rows = _norm_values(self._retry(lambda: r.Value))
        return f"{rng}（Tab 分隔）：\n{_fmt_rows(rows, limit=len(rows))}"

    def write(self, rng: str, values, sheet=None) -> str:
        if not isinstance(values, list) or not values:
            raise ValueError("values 要是二維陣列，例如 [[1, 2], [3, 4]]")
        values = [r if isinstance(r, list) else [r] for r in values]
        width = max(len(r) for r in values)
        values = [r + [None] * (width - len(r)) for r in values]
        if _cell_count(values) > MAX_WRITE_CELLS:
            raise ValueError(f"一次最多寫 {MAX_WRITE_CELLS} 格")
        backup = self.ensure_backup()
        ws = self._ws(sheet)
        top_left = ws.Range(rng).Cells(1, 1)
        target = ws.Range(top_left, top_left.Cells(len(values), width))
        self._retry(lambda: setattr(target, "Value", [tuple(r) for r in values]))
        return f"已寫入 {target.Address.replace('$', '')}（{len(values)} 列 × {width} 欄）。備份：{backup.name}"

    def sort(self, rng: str, key: str, ascending=True, has_header=True, sheet=None) -> str:
        backup = self.ensure_backup()
        ws = self._ws(sheet)
        r = ws.Range(rng)
        key = str(key).strip().upper()
        if not key.isalpha():
            raise ValueError("key 要是欄字母，例如 C")
        first_row = r.Row
        key_cell = ws.Range(f"{key}{first_row}")
        self._retry(lambda: r.Sort(Key1=key_cell, Order1=1 if ascending else 2,
                                   Header=1 if has_header else 2))
        return f"已依 {key} 欄{'由小到大' if ascending else '由大到小'}排序 {rng}。備份：{backup.name}"

    def add_chart(self, rng: str, chart_type: str, title: str = "", anchor: str = "", sheet=None) -> str:
        code = CHART_TYPES.get(str(chart_type).lower())
        if code is None:
            raise ValueError(f"不支援的圖表類型：{chart_type}（可用：{', '.join(CHART_TYPES)}）")
        backup = self.ensure_backup()
        ws = self._ws(sheet)
        src = ws.Range(rng)
        if anchor:
            a = ws.Range(anchor)
        else:  # 預設放在資料右邊隔兩欄
            a = src.Cells(1, src.Columns.Count + 3)
        left, top = float(a.Left), float(a.Top)

        def make():
            try:
                shape = ws.Shapes.AddChart2(-1, code, left, top, 480, 288)
                chart = shape.Chart
            except Exception:  # Excel 2010 以前沒有 AddChart2
                chart = ws.ChartObjects().Add(left, top, 480, 288).Chart
                chart.ChartType = code
            chart.SetSourceData(src)
            if title:
                chart.HasTitle = True
                chart.ChartTitle.Text = title
            return chart
        self._retry(make)
        return f"已加上{chart_type}圖（資料 {rng}{'，標題「' + title + '」' if title else ''}）。備份：{backup.name}"

    def format(self, rng: str, number_format=None, bold=None, fill=None, autofit=None, sheet=None) -> str:
        backup = self.ensure_backup()
        ws = self._ws(sheet)
        r = ws.Range(rng)
        done = []

        def apply():
            if number_format:
                r.NumberFormat = number_format
                done.append(f"數字格式 {number_format}")
            if bold is not None:
                r.Font.Bold = bool(bold)
                done.append("粗體" if bold else "取消粗體")
            if fill:
                r.Interior.Color = _hex_to_bgr(fill)
                done.append(f"底色 {fill}")
            if autofit:
                r.EntireColumn.AutoFit()
                done.append("自動欄寬")
        self._retry(apply)
        return f"{rng}：{'、'.join(done) or '沒有變更'}。備份：{backup.name}"

    # ---- 給引擎呼叫
    def run_tool(self, name: str, a: dict) -> ActionResult:
        a = a or {}
        try:
            if name == "excel_info":
                text = self.info(a.get("sheet"))
            elif name == "excel_read":
                text = self.read(a["range"], a.get("sheet"))
            elif name == "excel_write":
                text = self.write(a["range"], a.get("values"), a.get("sheet"))
            elif name == "excel_sort":
                text = self.sort(a["range"], a["key"], a.get("ascending", True),
                                 a.get("has_header", True), a.get("sheet"))
            elif name == "excel_add_chart":
                text = self.add_chart(a["range"], a.get("chart_type", "column"), a.get("title", ""),
                                      a.get("anchor", ""), a.get("sheet"))
            elif name == "excel_format":
                text = self.format(a["range"], a.get("number_format"), a.get("bold"), a.get("fill"),
                                   a.get("autofit"), a.get("sheet"))
            else:
                return ActionResult(text=f"Error: 不認得的 Excel 工具 {name}", is_error=True)
        except KeyError as e:
            return ActionResult(text=f"Error: 少了參數 {e}", is_error=True)
        except Exception as e:
            return ActionResult(text=f"Error: {e}", is_error=True)
        return ActionResult(text=text)


# ---------------------------------------------------------------- 假的 Excel（測試用）
class _FakeRange:
    def __init__(self, sheet, addr):
        self.sheet = sheet
        self.addr = addr
        import re
        m = re.fullmatch(r"([A-Z]+)(\d+)(?::([A-Z]+)(\d+))?", addr.replace("$", "").upper())
        if not m:
            raise ValueError(f"bad range {addr}")
        c1, r1, c2, r2 = m.group(1), int(m.group(2)), m.group(3) or m.group(1), int(m.group(4) or m.group(2))
        self.c1, self.r1, self.c2, self.r2 = _col(c1), r1, _col(c2), r2

    Row = property(lambda self: self.r1)
    Count = property(lambda self: (self.c2 - self.c1 + 1) * (self.r2 - self.r1 + 1))
    Address = property(lambda self: f"${_letters(self.c1)}${self.r1}:${_letters(self.c2)}${self.r2}")
    Left = property(lambda self: 64.0 * self.c1)
    Top = property(lambda self: 20.0 * self.r1)

    class _N:
        def __init__(self, n):
            self.Count = n
    Rows = property(lambda self: _FakeRange._N(self.r2 - self.r1 + 1))
    Columns = property(lambda self: _FakeRange._N(self.c2 - self.c1 + 1))

    def Cells(self, r, c):
        return _FakeRange(self.sheet, f"{_letters(self.c1 + c - 1)}{self.r1 + r - 1}")

    @property
    def Value(self):
        rows = tuple(tuple(self.sheet.cells.get((r, c)) for c in range(self.c1, self.c2 + 1))
                     for r in range(self.r1, self.r2 + 1))
        return rows if self.Count > 1 else rows[0][0]

    @Value.setter
    def Value(self, rows):
        for i, row in enumerate(rows):
            for j, v in enumerate(row):
                self.sheet.cells[(self.r1 + i, self.c1 + j)] = v

    def Sort(self, Key1, Order1, Header):
        start = self.r1 + (1 if Header == 1 else 0)
        rows = [[self.sheet.cells.get((r, c)) for c in range(self.c1, self.c2 + 1)]
                for r in range(start, self.r2 + 1)]
        k = Key1.c1 - self.c1
        rows.sort(key=lambda row: (row[k] is None, row[k]), reverse=(Order1 == 2))
        for i, row in enumerate(rows):
            for j, v in enumerate(row):
                self.sheet.cells[(start + i, self.c1 + j)] = v


def _col(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n


def _letters(n: int) -> str:
    s = ""
    while n:
        n, rem = divmod(n - 1, 26)
        s = chr(65 + rem) + s
    return s


class _FakeSheet:
    def __init__(self, name, rows):
        self.Name = name
        self.cells = {}
        for i, row in enumerate(rows):
            for j, v in enumerate(row):
                self.cells[(i + 1, j + 1)] = v
        self.charts = []
        sheet = self

        class _Shapes:
            def AddChart2(self, style, code, left, top, w, h):
                class _Chart:
                    def __init__(self):
                        self.ChartType = code
                        self.HasTitle = False
                        self.ChartTitle = type("T", (), {"Text": ""})()
                        self.source = None

                    def SetSourceData(self, src):
                        self.source = src.addr
                chart = _Chart()
                sheet.charts.append(chart)
                return type("S", (), {"Chart": chart})()
        self.Shapes = _Shapes()

    def Range(self, a, b=None):
        if b is not None:
            return _FakeRange(self, f"{_letters(a.c1)}{a.r1}:{_letters(b.c1)}{b.r1}")
        return _FakeRange(self, a)

    @property
    def UsedRange(self):
        if not self.cells:
            return _FakeRange(self, "A1")
        r = max(k[0] for k in self.cells)
        c = max(k[1] for k in self.cells)
        return _FakeRange(self, f"A1:{_letters(c)}{r}")


class FakeExcelApp:
    def __init__(self, rows, name="銷售.xlsx"):
        sheet = _FakeSheet("工作表1", rows)
        self.copies = []
        app = self

        class _WB:
            Name = name
            FullName = "C:\\資料\\" + name
            ActiveSheet = sheet

            class _Sheets:
                Count = 1

                def __call__(self, key):
                    return sheet
            Worksheets = _Sheets()

            def SaveCopyAs(self, path):
                app.copies.append(path)
                Path(path).write_bytes(b"fake")
        self.ActiveWorkbook = _WB()
        self.sheet = sheet
