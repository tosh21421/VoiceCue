"""v0.7 computer-use：執行層（座標換算、動作、停止機制、Excel）。全部用假的滑鼠鍵盤和假的 Excel。"""
import base64
import io

import pytest
from PIL import Image

from voicecue import computer_use as cu
from voicecue.cu_excel import ExcelController, FakeExcelApp


def _exec(width=3840, height=2160, left=0, top=0, **kw):
    screen = cu.ScreenRect(left, top, width, height)
    guard = cu.StopGuard(max_steps=kw.pop("max_steps", 50), max_minutes=kw.pop("max_minutes", 10))
    inp = cu.FakeInput(pos=kw.pop("pos", (500, 500)))
    ex = cu.ActionExecutor(screen, guard, capturer=cu.FakeCapturer(), inp=inp, settle=0,
                           sleep=lambda s: None, **kw)
    return ex, inp, guard


def test_scale_and_mapping_4k():
    s = cu.ScreenRect(0, 0, 3840, 2160)
    assert s.shot_size == (1568, 882)
    assert s.to_screen(0, 0) == (0, 0)
    x, y = s.to_screen(784, 441)
    assert abs(x - 1920) <= 2 and abs(y - 1080) <= 2
    assert s.to_screen(1568, 882) == (3839, 2159)  # 右下角不會超出螢幕
    with pytest.raises(cu.ActionError):
        s.to_screen(1600, 10)


def test_mapping_second_monitor_offset():
    s = cu.ScreenRect(-1920, 0, 1920, 1080)  # 主螢幕左邊的副螢幕
    assert s.scale == pytest.approx(1568 / 1920)
    x, y = s.to_screen(0, 0)
    assert (x, y) == (-1920, 0)
    assert s.to_shot(*s.to_screen(400, 300)) == (400, 300)


def test_small_screen_not_upscaled():
    s = cu.ScreenRect(0, 0, 1280, 720)
    assert s.scale == 1.0 and s.shot_size == (1280, 720)


def test_screenshot_is_resized_png():
    ex, _, _ = _exec()
    r = ex.run("screenshot", {})
    assert r.has_image and r.media_type == "image/png" and not r.is_error
    img = Image.open(io.BytesIO(base64.b64decode(r.image_b64)))
    assert img.size == (1568, 882)


def test_zoom_crops_physical_region():
    ex, _, _ = _exec()
    r = ex.run("zoom", {"region": [0, 0, 392, 220]})
    assert r.has_image
    left, top, w, h = ex.capturer.calls[-1]
    assert (left, top) == (0, 0) and abs(w - 960) <= 3 and abs(h - 539) <= 3


def test_click_moves_then_clicks_with_modifier():
    ex, inp, _ = _exec(width=1568, height=882)
    r = ex.run("left_click", {"coordinate": [100, 200], "text": "shift"})
    assert r.text == "OK"
    assert inp.log == [("move", 100, 200), ("mods_down", ("shift",)), ("click", "left", 1),
                       ("mods_up", ("shift",))]
    ex.run("double_click", {"coordinate": [10, 10]})
    assert inp.log[-1] == ("click", "left", 2)
    ex.run("right_click", {})
    assert inp.log[-1] == ("click", "right", 1)


def test_drag_scroll_type_key():
    ex, inp, _ = _exec(width=1568, height=882)
    ex.run("left_click_drag", {"start_coordinate": [1, 1], "coordinate": [50, 60]})
    assert [e[0] for e in inp.log] == ["move", "down", "move", "up"]
    inp.log.clear()
    ex.run("scroll", {"scroll_direction": "down", "scroll_amount": 5, "coordinate": [10, 10]})
    assert inp.log[-1] == ("scroll", 0, -5)
    ex.run("type", {"text": "營收" * 150})
    assert sum(len(e[1]) for e in inp.log if e[0] == "type") == 300
    ex.run("key", {"text": "ctrl+s"})
    assert inp.log[-1] == ("keys", ("ctrl", "s"))
    ex.run("key", {"text": "Page_Down", "repeat": 3})
    assert inp.log[-3:] == [("keys", ("page_down",))] * 3


def test_key_errors_are_tool_errors_not_crashes():
    ex, _, _ = _exec()
    r = ex.run("key", {"text": "ctrl+alt+Delete"})
    assert r.is_error and "不允許" in r.text
    r = ex.run("key", {"text": "hyperdrive"})
    assert r.is_error
    r = ex.run("left_click", {"coordinate": [99999, 1]})
    assert r.is_error and "超出" in r.text
    r = ex.run("teleport", {})
    assert r.is_error


def test_cursor_position_in_shot_space():
    ex, inp, _ = _exec(pos=(1920, 1080))
    r = ex.run("cursor_position", {})
    assert r.text == "X=784,Y=441"


def test_stop_event_and_corner_failsafe():
    ex, inp, guard = _exec()
    guard.request()
    with pytest.raises(cu.StopRequested):
        ex.run("screenshot", {})
    ex, inp, guard = _exec(pos=(2, 3))  # 使用者把滑鼠甩到左上角
    with pytest.raises(cu.StopRequested) as e:
        ex.run("left_click", {"coordinate": [500, 500]})
    assert "左上角" in str(e.value)
    assert ("click", "left", 1) not in inp.log


def test_corner_not_triggered_by_our_own_move():
    ex, inp, _ = _exec(width=1568, height=882)
    ex.run("left_click", {"coordinate": [0, 0]})  # Claude 自己點到角落（例如選全部的那格）
    r = ex.run("left_click", {"coordinate": [100, 100]})
    assert r.text == "OK"


def test_step_and_time_limits():
    ex, _, guard = _exec(max_steps=2)
    ex.run("screenshot", {})
    ex.run("screenshot", {})
    with pytest.raises(cu.StopRequested) as e:
        ex.run("screenshot", {})
    assert "上限" in str(e.value)
    ex, _, guard = _exec()
    guard.started -= 11 * 60
    with pytest.raises(cu.StopRequested) as e:
        ex.run("screenshot", {})
    assert "時間" in str(e.value)


def test_batch_halts_after_first_error():
    ex, inp, _ = _exec(width=1568, height=882)
    res = cu.run_batch(ex, [("left_click", {"coordinate": [1, 1]}),
                            ("key", {"text": "nosuchkey"}),
                            ("type", {"text": "x"})])
    assert [r.is_error for r in res] == [False, True, True]
    assert res[2].text == cu.HALT_TEXT
    assert ("type", "x") not in inp.log


def test_batch_routes_custom_tools():
    ex, _, _ = _exec()
    seen = []

    def other(name, args):
        seen.append(name)
        return cu.ActionResult(text="ok") if name == "report_progress" else None
    res = cu.run_batch(ex, [("report_progress", {"step": 1}), ("mystery", {})], run_other=other)
    assert res[0].text == "ok" and res[1].is_error and seen == ["report_progress", "mystery"]


# ---------------------------------------------------------------- Excel（假的 COM）
ROWS = [["品項", "數量", "單價"], ["蘋果", 30, 12], ["香蕉", 120, 5], ["芭樂", 75, 8]]


def test_excel_info_read(tmp_path):
    xl = ExcelController(tmp_path / "bk", app=FakeExcelApp(ROWS))
    r = xl.run_tool("excel_info", {})
    assert not r.is_error and "A1:C4" in r.text and "香蕉\t120\t5" in r.text
    r = xl.run_tool("excel_read", {"range": "B2:B4"})
    assert "120" in r.text
    assert xl.backup_path is None  # 只讀不備份


def test_excel_write_backs_up_once(tmp_path):
    app = FakeExcelApp(ROWS)
    xl = ExcelController(tmp_path / "bk", app=app)
    r = xl.run_tool("excel_write", {"range": "D1", "values": [["小計"], ["=B2*C2"]]})
    assert not r.is_error, r.text
    assert app.sheet.cells[(1, 4)] == "小計" and app.sheet.cells[(2, 4)] == "=B2*C2"
    xl.run_tool("excel_format", {"range": "D1", "bold": True})
    assert len(app.copies) == 1 and app.copies[0].endswith(".xlsx")
    assert "銷售-" in app.copies[0]


def test_excel_sort_and_chart(tmp_path):
    app = FakeExcelApp(ROWS)
    xl = ExcelController(tmp_path / "bk", app=app)
    r = xl.run_tool("excel_sort", {"range": "A1:C4", "key": "B", "ascending": False})
    assert not r.is_error, r.text
    assert [app.sheet.cells[(i, 1)] for i in range(1, 5)] == ["品項", "香蕉", "芭樂", "蘋果"]
    r = xl.run_tool("excel_add_chart", {"range": "A1:B4", "chart_type": "column", "title": "數量"})
    assert not r.is_error, r.text
    chart = app.sheet.charts[0]
    assert chart.ChartType == 51 and chart.ChartTitle.Text == "數量" and chart.source == "A1:B4"


def test_excel_errors(tmp_path):
    xl = ExcelController(tmp_path / "bk", app=FakeExcelApp(ROWS))
    assert xl.run_tool("excel_add_chart", {"range": "A1:B4", "chart_type": "radar3d"}).is_error
    assert xl.run_tool("excel_read", {}).is_error
    assert xl.run_tool("excel_sort", {"range": "A1:C4", "key": "12"}).is_error
