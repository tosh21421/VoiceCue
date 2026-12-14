import numpy as np
import pytest

from voicecue import config, geometry, planner
from voicecue.audio import resample_to_16k
from voicecue.brain import HeaderSplitter
from voicecue.deck import load_deck
from voicecue.hotkeys import HotkeyMatcher
from voicecue.region import parse_page, parse_region


@pytest.mark.parametrize("text,label", [
    ("右上角那塊幫我補充一下", "右上"), ("幫我補充左下角的圖", "左下"),
    ("右上方的表格", "右上"), ("中間那張圖", "中間"), ("帮我补充右边那块", "右邊"),
    ("上方的標題", "上方"), ("top right please", "右上"),
])
def test_region(text, label):
    r = parse_region(text)
    assert r is not None and r.label == label


def test_region_none():
    assert parse_region("幫我補充這頁的重點") is None


def test_region_top_right_rect():
    x, y, w, h = parse_region("右上角").rect
    assert x == pytest.approx(2 / 3) and y == 0 and w == pytest.approx(1 / 3)


@pytest.mark.parametrize("text,page", [("第三頁右上", 3), ("第12頁", 12), ("第十二張", 12),
                                       ("slide 5", 5), ("第二十頁", 20), ("右上角", None)])
def test_page(text, page):
    assert parse_page(text) == page


def test_transparency_mapping_and_persist(tmp_path):
    assert config.transparency_to_alpha(60) == 102
    assert config.transparency_to_alpha(80) < config.transparency_to_alpha(30)  # 越大越透明
    assert config.clamp_transparency(150) == 95 and config.clamp_transparency("x") == 60
    p = tmp_path / "settings.json"
    s = config.Settings.load(p)
    assert s.transparency == 60
    s.transparency = 75
    s.save()
    assert config.Settings.load(p).transparency == 75


def test_secret_session_fallback():
    config.set_secret("groq", "abc")
    assert config.get_secret("groq") == "abc"
    config.clear_all_secrets()
    assert config.get_secret("groq") == ""


def test_deck_and_snap(make_pptx):
    d = load_deck(make_pptx())
    assert len(d.slides) == 3 and d.aspect == pytest.approx(16 / 9, rel=0.01)
    s = d.slide(2)
    assert "溫室監測" in s.title and "節水率" in s.notes
    assert "ESP32" in d.text_for_prompt()
    snap = geometry.snap_to_shape(parse_region("右上角").rect, s.shapes)
    assert snap is not None
    x, y, w, h = snap
    assert 0.66 < x < 0.71 and y < 0.06 and 0.26 < w < 0.32


def test_letterbox_4_3_on_16_9():
    ax, ay, aw, ah = geometry.slide_area_on_screen(1920, 1080, 4 / 3)
    assert (ax, ay, aw, ah) == (240.0, 0.0, 1440.0, 1080.0)


def test_planner_snaps_with_deck(make_pptx):
    d = load_deck(make_pptx())
    p = planner.plan_pending(parse_region("第二頁右上角"), 2, d, 1920, 1080)
    assert p.snapped
    x, y, w, h = p.rect
    assert 1270 < x < 1370 and y < 60 and w > 450


def test_planner_without_deck_and_without_region():
    p = planner.plan_pending(parse_region("右上"), None, None, 1920, 1080)
    assert p.rect == (1280, 0, 640, 360) and not p.snapped
    p2 = planner.plan_pending(None, None, None, 1920, 1080)
    assert p2.rect[0] > 300 and p2.label is None


def test_refine_with_header():
    region = parse_region("右上")
    p = planner.plan_pending(region, None, None, 1920, 1080)
    inside = planner.refine_with_header(p, {"slide": 2, "box": [0.72, 0.05, 0.25, 0.2]}, None, region, 1920, 1080)
    assert inside == (1382, 54, 480, 216)
    outside = planner.refine_with_header(p, {"slide": 2, "box": [0.05, 0.6, 0.2, 0.2]}, None, region, 1920, 1080)
    assert outside is None
    assert planner.refine_with_header(p, {"box": "壞掉"}, None, region, 1920, 1080) is None


def test_expand_for_content_stays_on_screen():
    assert geometry.expand_for_content((1800, 0, 120, 100), 1920, 1080, 0.3, 0.26) == (1344, 0, 576, 280)


def _split(chunks):
    ev = []
    sp = HeaderSplitter(lambda k, d: ev.append((k, d)))
    for c in chunks:
        sp.feed(c)
    sp.finish()
    return ev


def test_header_splitter_chunked():
    ev = _split(['{"slide": 3, "bo', 'x": [0.7,0.1,0.2,0.2]}\n# 標', '題\n- 重點'])
    assert ev[0] == ("header", {"slide": 3, "box": [0.7, 0.1, 0.2, 0.2]})
    assert "".join(d for k, d in ev if k == "text") == "# 標題\n- 重點"


def test_header_splitter_think_and_no_header():
    ev = _split(["<think>想一下</think>\n", "# 只有內容\n- a"])
    assert ev[0] == ("header", {"slide": None, "box": None})
    assert "想一下" not in "".join(str(d) for _, d in ev)
    assert "".join(d for k, d in ev if k == "text").strip() == "# 只有內容\n- a"


def test_hotkeys():
    got = []
    m = HotkeyMatcher({"talk": "f8", "dismiss": "f9", "pin": "shift+f9",
                       "more_transparent": "ctrl+shift+up"}, got.append)
    m.press("f8"); m.press("f8"); m.press("f8"); m.release("f8")
    m.press("f9"); m.release("f9")
    m.press("shift"); m.press("f9"); m.release("f9"); m.release("shift")
    m.press("ctrl"); m.press("shift"); m.press("up"); m.release("up")
    assert got == ["talk_down", "talk_up", "dismiss", "pin", "more_transparent"]


def test_resample():
    out = resample_to_16k(np.zeros(48000, np.float32), 48000)
    assert abs(len(out) - 16000) <= 1


def test_refine_when_slide_is_not_fullscreen():
    """v0.4.1：在 Google 簡報編輯畫面講「右上角」，要框投影片的右上，不是螢幕右上（使用者回報的情況）。"""
    W, H = 2512, 1321
    region = parse_region("幫我看一下右上角這個36小時跟3.2小時是怎麼來的")
    p = planner.plan_pending(region, None, None, W, H)
    assert p.rect[1] == 0 and p.rect[0] > W * 0.55            # 第一次：還不知道投影片在哪，先框螢幕右上
    area = [530 / W, 327 / H, 1618 / W, 910 / H]               # 截圖裡投影片的位置
    chart = [1260 / W, 540 / H, 820 / W, 300 / H]              # 長條圖
    new = planner.refine_with_header(p, {"slide": 3, "area": area, "box": chart}, None, region, W, H)
    assert new == geometry.screen_frac_to_pixels(chart, W, H)
    # 模型只給了投影片範圍、沒給框：改框投影片的右上角那格
    new2 = planner.refine_with_header(p, {"slide": 3, "area": area, "box": None}, None, region, W, H)
    x, y, w, h = new2
    assert 530 + 1618 * 0.6 < x < 1700 and 320 < y < 340 and x + w <= 2150
    # 下一題：記住投影片範圍，灰框一開始就框在投影片右上
    a_px = planner.area_from_header({"area": area}, W, H)
    p2 = planner.plan_pending(region, None, None, W, H, area_px=a_px)
    assert p2.rect == new2
    # 模型框在投影片另一頭（左下）就不採用
    far = [600 / W, 1000 / H, 300 / W, 150 / H]
    assert planner.refine_with_header(p2, {"area": area, "box": far}, None, region, W, H) is None
    # 不合理的範圍（太小）忽略
    assert planner.area_from_header({"area": [0.1, 0.1, 0.05, 0.05]}, W, H) is None


def test_prompt_asks_for_slide_area():
    from voicecue.prompts import SYSTEM_RULES, build_user_text
    assert '"area"' in SYSTEM_RULES and "投影片上的方位" in SYSTEM_RULES
    assert "投影片上「右上」" in build_user_text("右上角", "右上", None, True)


def test_header_splitter_keeps_area():
    got = []
    hs = HeaderSplitter(lambda k, d: got.append((k, d)))
    hs.feed('{"slide": 3, "area": [0.21, 0.25, 0.64, 0.69], "box": [0.5, 0.41, 0.33, 0.23]}\n# 標題\n- 重點')
    hdr = [d for k, d in got if k == "header"][0]
    assert hdr["area"] == [0.21, 0.25, 0.64, 0.69] and hdr["box"][0] == 0.5
