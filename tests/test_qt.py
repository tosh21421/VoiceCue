"""不開真的螢幕（offscreen）測 Qt 部分：補充框透明度、控制條記住透明度、整條流程。"""
import json
import time

import pytest
from PySide6.QtCore import QRect

from voicecue import config


def pump(qapp, cond, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        qapp.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_overlay_alpha_matches_slider(qapp):
    from voicecue.overlay import OverlayBox
    o = OverlayBox("Noto Sans CJK TC", 60)
    o.show_pending(QRect(100, 100, 600, 300), "右上角那塊幫我補充")
    img = o.grab().toImage()
    c = img.pixelColor(30, 280)          # 框內、沒有字的地方
    assert abs(c.alpha() - 102) <= 2     # 60% 透明 → alpha 102
    assert abs(c.red() - 128) <= 3 and abs(c.green() - 136) <= 3
    o.set_transparency(85)
    assert abs(o.grab().toImage().pixelColor(30, 280).alpha() - 38) <= 2
    o.hide_now()


def test_overlay_content_fits(qapp):
    from voicecue.overlay import OverlayBox, parse_blocks
    o = OverlayBox("Noto Sans CJK TC", 60)
    o.show_pending(QRect(0, 0, 500, 260), "x")
    o.append_text("# 標題\n- 第一點很長很長很長很長很長很長很長很長很長\n- 二\n- 三\n- 四\n- 五\n")
    assert o.mode == "content"
    size, items = o.layout_blocks(468, 228, parse_blocks(o.body))
    assert sum(h for _, _, h in items) <= 228 and size >= 11
    o.grab()
    o.hide_now()


def test_controlbar_slider_saves(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "settings.json")
    from voicecue.app import Controller
    c = Controller(qapp)
    assert c.bar.slider.value() == 60
    c.bar.slider.setValue(80)                        # 像點在軌道上
    assert json.loads((tmp_path / "settings.json").read_text("utf-8"))["transparency"] == 80
    assert c.overlay.transparency == 80
    c.on_action("less_transparent")                  # 熱鍵 Ctrl+Shift+Down
    assert c.bar.slider.value() == 70 and config.Settings.load(tmp_path / "settings.json").transparency == 70
    c2 = Controller(qapp)                            # 重開程式：照上次的值
    assert c2.bar.slider.value() == 70 and c2.overlay.transparency == 70


def _run_request(qapp, c, text):
    c.req_id += 1
    c.cur = {"t0": time.perf_counter()}
    c.on_transcript(c.req_id, text)
    return c.req_id


def test_flow_demo_brain_top_right(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "settings.json")
    from voicecue.app import Controller
    c = Controller(qapp)
    c.s.brain = "demo"
    _run_request(qapp, c, "右上角那塊幫我補充一下")
    g = c.target_screen().geometry()
    assert c.overlay.mode == "pending" and c.overlay.isVisible()
    r = c.overlay.geometry()
    assert r.x() >= g.x() + g.width() * 2 // 3 - 1 and r.y() == g.y()   # 灰框在右上那一格
    assert pump(qapp, lambda: "示範" in c.overlay.body and c.overlay._hide_timer.isActive())
    r2 = c.overlay.geometry()
    assert r2.right() <= g.right() + 1 and r2.width() >= int(g.width() * 0.3)   # 撐大但不出螢幕
    c.on_action("dismiss")
    assert not c.overlay.isVisible()


def test_flow_claude_via_fake_server(qapp, tmp_path, monkeypatch, make_pptx):
    from test_network import REPLY, Fake, anthropic_sse, send
    fake = Fake(lambda h, b, n: send(h, 200, anthropic_sse(REPLY), "text/event-stream"))
    monkeypatch.setenv("ANTHROPIC_BASE_URL", fake.url)
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "settings.json")
    config.set_secret("claude", "test-key")
    try:
        from voicecue.app import Controller
        from voicecue.deck import load_deck
        c = Controller(qapp)
        c.s.brain = "claude"
        c.deck = load_deck(make_pptx())
        _run_request(qapp, c, "第二頁右上角幫我補充")
        assert c.cur["plan"].snapped                   # 有簡報 + 頁碼 → 貼齊圖文框
        assert pump(qapp, lambda: "LoRa" in c.overlay.body and c.overlay._hide_timer.isActive())
        assert "t_first" in c.cur
    finally:
        fake.close()
        config.clear_all_secrets()


def test_flow_missing_key_and_timeout(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "settings.json")
    config.clear_all_secrets()
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    from voicecue.app import Controller
    c = Controller(qapp)
    c.s.brain = "claude"
    _run_request(qapp, c, "右上角補充")
    assert c.overlay.mode == "error" and "金鑰" in c.overlay.message

    from voicecue import brain as brain_mod
    c.s.brain = "demo"
    c.s.timeout_seconds = 1
    monkeypatch.setattr(brain_mod.DemoBrain, "__init__", lambda self, delay=5, char_delay=0: (
        setattr(self, "delay", 5), setattr(self, "char_delay", 0)) and None)
    _run_request(qapp, c, "左下角補充")
    assert pump(qapp, lambda: c.overlay.mode == "error", timeout=4)
    assert "秒還沒有回應" in c.overlay.message


def test_test_box_button(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "settings.json")
    from voicecue.app import Controller
    c = Controller(qapp)
    c.bar.btn_test.click()
    assert c.overlay.mode == "pending"
    assert pump(qapp, lambda: c.overlay.mode == "content" and "示範" in c.overlay.body)


def test_settings_dialog_save(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "settings.json")
    from voicecue import settings_dialog
    from voicecue.settings_dialog import SettingsDialog
    warned = []
    monkeypatch.setattr(settings_dialog.QMessageBox, "warning", lambda *a: warned.append(a))
    s = config.Settings.load()
    d = SettingsDialog(s, ["螢幕A 1920×1080", "投影機 1280×720"], ["USB Mic"])
    d.brain.setCurrentIndex(d.brain.findData("local"))
    d.claude_key.setText("sk-ant-test")
    d.screen.setCurrentIndex(1)
    d.mic.setCurrentIndex(d.mic.findData("USB Mic"))
    d.pptx.setText('"C:\\簡報\\demo.pptx"')
    d._save()
    data = json.loads((tmp_path / "settings.json").read_text("utf-8"))
    assert data["brain"] == "local" and data["screen_index"] == 1 and data["mic_device"] == "USB Mic"
    assert data["pptx_path"] == "C:\\簡報\\demo.pptx"
    assert "sk-ant" not in (tmp_path / "settings.json").read_text("utf-8")   # 金鑰不進設定檔
    assert config.get_secret("claude") == "sk-ant-test"
    config.clear_all_secrets()


def test_settings_dialog_cli_fields(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "settings.json")
    from voicecue.settings_dialog import SettingsDialog
    s = config.Settings.load()
    d = SettingsDialog(s, ["螢幕A"], [])
    assert d.brain.currentData() == "cli" and d.brain.itemData(0) == "cli"   # 預設、而且排第一個
    d.cli_command.setText('"C:\\Users\\me\\.local\\bin\\claude.exe"')
    d.send_screenshot.setChecked(False)
    d.cli_timeout.setValue(40)
    d.cli_custom.setText("copilot -p {prompt_file}")
    d._save()
    data = json.loads((tmp_path / "settings.json").read_text("utf-8"))
    assert data["cli_command"] == "C:\\Users\\me\\.local\\bin\\claude.exe" and data["send_screenshot"] is False
    assert data["cli_timeout_seconds"] == 40 and data["cli_custom_command"] == "copilot -p {prompt_file}"
    d.grab().save(str(tmp_path / "dlg.png"))


def test_controlbar_dismiss_and_pin_buttons(qapp, tmp_path, monkeypatch):
    """控制條的「收起」「留住」按鈕：框不在時變灰；留住後不會自動消失；收起馬上關掉。"""
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "settings.json")
    from voicecue.app import Controller
    c = Controller(qapp)
    c.s.auto_hide_seconds = 1
    assert not c.bar.btn_dismiss.isEnabled() and not c.bar.btn_pin.isEnabled()
    c.bar.btn_test.click()                                         # 試框
    assert c.overlay.isVisible() and c.bar.btn_dismiss.isEnabled() and c.bar.btn_pin.isEnabled()
    c.bar.btn_pin.click()                                          # 還在「正在補充中」就先留住
    assert c.overlay.pinned and c.bar.btn_pin.isChecked() and c.bar.btn_pin.text() == "取消留住"
    assert pump(qapp, lambda: c.overlay.mode == "content" and "示範" in c.overlay.body)
    pump(qapp, lambda: False, timeout=2.0)                         # 超過自動收起的 1 秒
    assert c.overlay.isVisible() and c.overlay.mode == "content"   # 留住了，沒有消失
    c.bar.btn_pin.click()                                          # 取消留住 → 照常自動收起
    assert not c.overlay.pinned and c.bar.btn_pin.text() == "留住"
    assert pump(qapp, lambda: c.overlay.mode == "hidden", timeout=4)
    assert not c.bar.btn_dismiss.isEnabled() and not c.bar.btn_pin.isChecked()
    c.bar.btn_test.click()
    assert c.overlay.mode == "pending"
    c.bar.btn_dismiss.click()                                      # 收起：馬上關，也取消正在跑的補充
    assert c.overlay.mode == "hidden" and not c.overlay.isVisible() and c.cancel.is_set()
    pump(qapp, lambda: False, timeout=2.0)
    assert c.overlay.mode == "hidden"                              # 被取消的補充不會再冒出來
    c.on_action("pin")                                             # 沒有框時按留住：只提示
    assert "沒有補充框" in c.bar.status.toolTip()
