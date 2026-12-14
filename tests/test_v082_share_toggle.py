"""v0.8.2 會議小窗標題列的「截圖看不到／看得到」按鈕：按了馬上套用、會記住、設定頁存檔也會套用。"""
from voicecue import config, winutil


def _panel(tmp_path, monkeypatch, calls):
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "settings.json")
    monkeypatch.setattr(winutil, "set_exclude_from_capture", lambda wid, ex: calls.append(ex) or True)
    from voicecue import meeting_panel
    monkeypatch.setattr(meeting_panel.winutil, "set_exclude_from_capture",
                        lambda wid, ex: calls.append(ex) or True)
    s = config.Settings.load()
    return s, meeting_panel.MeetingPanel(s)


def test_default_hidden_and_button_text(qapp, tmp_path, monkeypatch):
    calls = []
    s, p = _panel(tmp_path, monkeypatch, calls)
    assert s.meet_hide_from_share is True
    assert "看不到" in p.btn_share.text()
    p.show_panel()
    assert calls == [True] and p.hidden_from_share
    p.hide_panel()


def test_click_toggles_immediately_and_saves(qapp, tmp_path, monkeypatch):
    calls = []
    s, p = _panel(tmp_path, monkeypatch, calls)
    seen = []
    p.shareToggled.connect(seen.append)
    p.show_panel()
    p.btn_share.click()
    assert calls[-1] is False and not p.hidden_from_share
    assert "看得到" in p.btn_share.text() and "看得到" in p.status.text()
    assert seen == [False]
    assert config.Settings.load().meet_hide_from_share is False          # 有存檔
    p.btn_share.click()
    assert calls[-1] is True and p.hidden_from_share and "看不到" in p.btn_share.text()
    assert config.Settings.load().meet_hide_from_share is True
    p.hide_panel()


def test_closed_panel_only_updates_button(qapp, tmp_path, monkeypatch):
    calls = []
    s, p = _panel(tmp_path, monkeypatch, calls)
    s.meet_hide_from_share = False
    p.apply_share_setting()                    # 設定頁存檔時會呼叫
    assert calls == [] and "看得到" in p.btn_share.text()
    p.show_panel()
    assert calls == [False]
    p.hide_panel()


def test_failure_note_in_tooltip(qapp, tmp_path, monkeypatch):
    s, p = _panel(tmp_path, monkeypatch, [])
    from voicecue import meeting_panel
    monkeypatch.setattr(meeting_panel.winutil, "set_exclude_from_capture", lambda wid, ex: False)
    p.show_panel()
    assert not p.hidden_from_share and "Windows" in p.btn_share.toolTip()
    p.hide_panel()


def test_turning_off_rebuilds_window(qapp, tmp_path, monkeypatch):
    """設過「看不到」的視窗改回「看得到」時要換一個新視窗，不靠 Windows 解除。"""
    calls = []
    s, p = _panel(tmp_path, monkeypatch, calls)
    p.show_panel()
    first = int(p.winId())
    p.btn_share.click()
    assert p.rebuilt == 1 and int(p.winId()) != first and p.isVisible()
    assert calls == [True, False] and not p.hidden_from_share
    p.btn_share.click()                         # 再改回看不到：不用重建
    assert p.rebuilt == 1 and calls[-1] is True


def test_settings_off_then_reopen_rebuilds(qapp, tmp_path, monkeypatch):
    calls = []
    s, p = _panel(tmp_path, monkeypatch, calls)
    p.show_panel(); first = int(p.winId())
    p.hide_panel()
    s.meet_hide_from_share = False              # 設定頁取消勾選後再打開小窗
    p.apply_share_setting()
    p.show_panel()
    assert p.rebuilt == 1 and int(p.winId()) != first and calls[-1] is False
    p.hide_panel()


def test_should_yield_top_rules():
    y = winutil.should_yield_top
    assert y(False, "ScreenClippingHost.exe", "x", True)          # Win+Shift+S
    assert y(False, "LINE.exe", "Qt5QWindow", False)               # LINE 截圖
    assert y(False, "other.exe", "SomeOverlay", True)              # 別人的最上層視窗
    assert not y(False, "POWERPNT.EXE", "screenClass", True)       # 投影片放映照舊拉上來
    assert not y(False, "chrome.exe", "Chrome_WidgetWin_1", False)
    assert not y(True, "python.exe", "Qt", True)                   # 自己的視窗


def test_keep_topmost_yields_to_capture_tool(monkeypatch):
    raised = []
    monkeypatch.setattr(winutil.sys, "platform", "win32")
    monkeypatch.setattr(winutil, "force_topmost", lambda wid: raised.append(wid))
    monkeypatch.setattr(winutil, "_foreground_info", lambda: (False, "SnippingTool.exe", "x", True))
    winutil.keep_topmost(5)
    assert raised == []
    monkeypatch.setattr(winutil, "_foreground_info", lambda: (False, "POWERPNT.EXE", "screenClass", True))
    winutil.keep_topmost(5)
    monkeypatch.setattr(winutil, "_foreground_info", lambda: None)   # 讀不到就照舊
    winutil.keep_topmost(6)
    assert raised == [5, 6]
