"""v0.7 畫面：設定頁 computer-use 分頁、控制條模型行與停止鈕、確認／進度面板、分流。"""
from types import SimpleNamespace

from PySide6.QtCore import QRect

from voicecue import config


def test_settings_cu_tab_defaults_and_save(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "settings.json")
    from voicecue.settings_dialog import SettingsDialog
    s = config.Settings.load()
    assert s.cu_enabled is False and s.hotkey_cu == ""          # 預設關
    d = SettingsDialog(s, ["螢幕A", "螢幕B"], [], skills_dir=tmp_path / "sk")
    names = [d.tabs.tabText(i) for i in range(d.tabs.count())]
    assert "computer-use" in names
    assert d.cu_enabled.isChecked() is False and d.cu_screen.currentData() == -1
    d.cu_enabled.setChecked(True)
    d.cu_screen.setCurrentIndex(d.cu_screen.findData(1))
    d.cu_steps.setValue(40); d.cu_minutes.setValue(5); d.cu_hotkey.setText("Ctrl+F8")
    d._save()
    s2 = config.Settings.load()
    assert (s2.cu_enabled, s2.cu_screen, s2.cu_max_steps, s2.cu_max_minutes, s2.hotkey_cu) == (True, 1, 40, 5, "ctrl+f8")


def test_controlbar_model_line_and_stop(qapp):
    from voicecue.controlbar import ControlBar
    b = ControlBar()
    b.set_model("雲端・OpenAI・chat-a", "tip")
    assert b.model_label.toolTip().startswith("模型：雲端・OpenAI・chat-a")
    b.set_cu_enabled(True)
    assert "computer-use 開" in b.model_label.toolTip()
    assert b.btn_cu_stop.isHidden()
    b.set_cu_running(True); assert not b.btn_cu_stop.isHidden()
    hit = []
    b.cuStopRequested.connect(lambda: hit.append(1))
    b.btn_cu_stop.click(); assert hit == [1]


def test_panels(qapp):
    from voicecue.cu_engine import Plan
    from voicecue.cu_panel import CuPlanPanel, CuProgressPanel
    geo = QRect(0, 0, 1920, 1080)
    pp = CuPlanPanel()
    acc, rej = [], []
    pp.accepted.connect(lambda: acc.append(1)); pp.rejected.connect(lambda: rej.append(1))
    pp.show_planning("幫我排序", "用：雲端", geo); assert pp.mode == "planning"
    plan = Plan(summary="排序並畫圖", steps=["排序", "畫圖"], warnings=["會改到 A 欄"], can_do=True)
    pp.show_plan(plan, "用：雲端", "Excel 加速", "上限", geo); assert pp.mode == "confirm"
    lay = pp.layout()
    assert pp.height() >= lay.totalHeightForWidth(pp.width())   # 換行的字不會被切掉
    pp._on_start(); assert acc == [1]
    pp.show_plan(plan, "用：雲端", "", "", geo); pp._on_cancel(); assert rej == [1]
    pp.show_result("做完了", "好了", "備份", geo); assert pp.mode == "result"
    pp.close_panel(); assert pp.mode == "hidden"
    pr = CuProgressPanel()
    pr.start(4, geo); pr.set_progress(2, 4, "排序中"); pr.set_action(3, "excel_sort")
    assert abs(pr.fraction() - 0.375) < 1e-6 and pr.actions == 3
    pr.finish()


def test_cu_routing(qapp, monkeypatch):
    from voicecue import cu_controller
    ctl = SimpleNamespace(s=SimpleNamespace(cu_enabled=False, font_family="Arial", brain="local"),
                          bar=SimpleNamespace(set_status=lambda t: msgs.append(t)),
                          overlay=SimpleNamespace(show_error=lambda m, **k: errs.append(m), hide_now=lambda: None))
    msgs, errs = [], []
    cu = cu_controller.CuController(ctl)
    assert not cu.wants("幫我把數字排序")                      # 模式關著：照常補充
    ctl.s.cu_enabled = True
    assert cu.wants("幫我把數字排序並畫圖") and not cu.wants("右上角補充一下")
    cu.arm_next(); assert cu.wants("右上角補充一下")           # 熱鍵：下一句一定交給它
    assert not cu.wants("右上角補充一下")                       # 只管一句
    cu.start("幫我排序")                                         # 本地模型不支援
    assert errs and "需要 Claude" in errs[0] and cu.state == "idle"
    assert cu.stop() is False


def test_action_words_ba():
    from voicecue.cu_engine import is_action_request
    assert is_action_request("幫我把 B 欄由大到小排序")
    assert not is_action_request("幫我把這頁重點講一下")


def test_controller_full_cu_flow(qapp, tmp_path, monkeypatch):
    """說一句 → 列步驟面板 → 按開始 → 假 Claude 點一下、回報進度 → 結果面板。滑鼠鍵盤和截圖是假的。"""
    import json as _json
    import anthropic
    from test_qt import pump
    from voicecue import computer_use as cu, cu_controller
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "settings.json")
    monkeypatch.setattr(cu, "MssCapturer", cu.FakeCapturer)
    fake_inp = cu.FakeInput()
    monkeypatch.setattr(cu, "PynputInput", lambda: fake_inp)
    monkeypatch.setattr(cu_controller, "physical_monitor", lambda scr: {"left": 0, "top": 0, "width": 1920, "height": 1080})
    monkeypatch.setattr(cu_controller, "virtual_origin", lambda: (0, 0))
    monkeypatch.setattr(cu_controller, "excel_available", lambda s: False)
    B = SimpleNamespace
    plan_json = _json.dumps({"summary": "排序並畫圖", "steps": ["排序", "畫圖"], "warnings": [], "can_do": True})
    turns = [
        ([B(type="text", text=plan_json)], "end_turn"),
        ([B(type="tool_use", id="t1", name="report_progress", input={"step": 1, "total": 2, "text": "排序"}),
          B(type="tool_use", id="t2", name="left_click", input={"coordinate": [100, 50]}, toolset_name="computer")],
         "tool_use"),
        ([B(type="text", text="已經排好也畫好圖了。")], "end_turn"),
    ]
    calls = []

    class Msgs:
        def create(self, **kw):
            calls.append(kw)
            content, stop = turns.pop(0)
            return B(content=content, stop_reason=stop, model="claude-opus-5-5")
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kw: B(messages=Msgs()))
    config.set_secret("claude", "test-key")
    try:
        from voicecue.app import Controller
        c = Controller(qapp)
        c.s.brain = "claude"
        c.s.cu_enabled = True
        c.req_id += 1
        c.cur = {"t0": 0.0}
        c.on_transcript(c.req_id, "我不會處理這些數字 幫我調整一下 要排序跟做圖")
        assert c.cu.state == "planning" and c.cu.plan_panel.mode == "planning"
        assert pump(qapp, lambda: c.cu.state == "confirm")
        assert c.cu.plan_panel.mode == "confirm" and c.overlay.mode == "hidden"   # 沒有走一般補充
        c.cu.plan_panel._on_start()
        assert pump(qapp, lambda: c.cu.state == "idle", timeout=10)
        assert c.cu.plan_panel.mode == "result" and "做完了" in c.cu.plan_panel.title.text()
        assert fake_inp.log[0] == ("keys", ("esc",))                   # 先按 Esc 清掉 Excel 的 F8 狀態
        assert any(x[0] == "click" for x in fake_inp.log)
        assert c.cu.progress.actions >= 1
        assert len(calls) == 3
        # 停止鍵：閒置時 F9 關掉結果面板
        c.on_action("dismiss")
        assert c.cu.plan_panel.mode == "hidden"
    finally:
        config.clear_all_secrets()
