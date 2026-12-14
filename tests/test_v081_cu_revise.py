"""v0.8.1 computer-use：看了步驟可以只補充要改的地方、用說的開始／取消、取消或沒列出步驟時控制條狀態會更新。"""
import json
import threading
from types import SimpleNamespace as B

from voicecue import config


def setup(qapp, tmp_path, monkeypatch, plans, gate=None):
    import anthropic
    from voicecue import computer_use as cu, cu_controller
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "settings.json")
    monkeypatch.setattr(cu, "MssCapturer", cu.FakeCapturer)
    fake_inp = cu.FakeInput()
    monkeypatch.setattr(cu, "PynputInput", lambda: fake_inp)
    monkeypatch.setattr(cu_controller, "physical_monitor", lambda scr: {"left": 0, "top": 0, "width": 1920, "height": 1080})
    monkeypatch.setattr(cu_controller, "virtual_origin", lambda: (0, 0))
    monkeypatch.setattr(cu_controller, "excel_available", lambda s: False)
    calls = []

    class Msgs:
        def create(self, **kw):
            calls.append(kw)
            item = plans.pop(0)
            if gate is not None and len(calls) == 1:
                gate.wait(5)
            if isinstance(item, tuple):
                return B(content=item[0], stop_reason=item[1], model="claude-opus-5-5")
            return B(content=[B(type="text", text=json.dumps(item, ensure_ascii=False))], stop_reason="end_turn",
                     model="claude-opus-5-5")
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kw: B(messages=Msgs()))
    config.set_secret("claude", "test-key")
    from voicecue.app import Controller
    c = Controller(qapp)
    c.s.brain = "claude"
    c.s.cu_enabled = True
    return c, calls, fake_inp


def say(c, text):
    c.req_id += 1
    c.cur = {"t0": 0.0}
    c.on_transcript(c.req_id, text)


def user_text(kw) -> str:
    return json.dumps(kw["messages"], ensure_ascii=False, default=str)


P1 = {"summary": "排序並畫長條圖", "steps": ["依一月排序", "畫長條圖"], "warnings": [], "can_do": True}
P2 = {"summary": "排序並畫折線圖", "steps": ["依一月排序", "畫折線圖"], "warnings": [], "can_do": True}


def test_revise_keeps_request_and_previous_steps(qapp, tmp_path, monkeypatch):
    from test_qt import pump
    c, calls, _ = setup(qapp, tmp_path, monkeypatch, [P1, P2, P1])
    try:
        say(c, "幫我把這些數字排序再做一張圖")
        assert pump(qapp, lambda: c.cu.state == "confirm")
        assert "F8" in c.cu.plan_panel.note.text() and c.cu.plan_panel.btn_revise.isVisibleTo(c.cu.plan_panel)
        c.cu.plan_panel.btn_revise.click()
        assert "F8" in c.bar.status.toolTip()
        say(c, "圖改成折線圖")                                   # 只講要改的地方，不用從頭說
        assert c.cu.state == "planning" and "補充" in c.cu.plan_panel.summary.text()
        assert pump(qapp, lambda: c.cu.state == "confirm")
        t = user_text(calls[1])
        assert "幫我把這些數字排序再做一張圖" in t and "圖改成折線圖" in t and "畫長條圖" in t   # 原本的要求＋上一版步驟＋補充
        assert "改好了" in c.cu.plan_panel.title.text() and "折線圖" in c.cu.plan_panel.steps.text()
        assert c.cu.plan.request == "幫我把這些數字排序再做一張圖（補充：圖改成折線圖）"
        say(c, "取消")
        assert c.cu.state == "idle" and c.cu.plan_panel.mode == "hidden"
        assert "已取消" in c.bar.status.toolTip()
        say(c, "幫我把這些數字排序再做一張圖")                     # 新的一次：補充清空
        assert c.cu.extras == [] and c.cu.request == "幫我把這些數字排序再做一張圖"
        assert pump(qapp, lambda: c.cu.state == "confirm")
        c.cu.plan_panel.btn_cancel.click()
    finally:
        config.clear_all_secrets()


def test_cancel_button_updates_status(qapp, tmp_path, monkeypatch):
    from test_qt import pump
    c, calls, _ = setup(qapp, tmp_path, monkeypatch, [P1])
    try:
        say(c, "幫我排序")
        assert pump(qapp, lambda: c.cu.state == "confirm")
        c.cu.plan_panel.btn_cancel.click()
        assert c.cu.state == "idle" and "已取消" in c.bar.status.toolTip()
        pump(qapp, lambda: False, timeout=0.3)
        assert "已取消" in c.bar.status.toolTip()
    finally:
        config.clear_all_secrets()


def test_cancel_while_planning_then_late_answer_ignored(qapp, tmp_path, monkeypatch):
    from test_qt import pump
    gate = threading.Event()
    c, calls, _ = setup(qapp, tmp_path, monkeypatch, [P1], gate=gate)
    try:
        say(c, "幫我排序")
        assert pump(qapp, lambda: len(calls) == 1)
        assert c.cu.plan_panel.mode == "planning"
        c.cu.plan_panel.btn_cancel.click()
        assert "已取消" in c.bar.status.toolTip()
        gate.set()                                            # 晚到的計畫不能把面板叫回來
        pump(qapp, lambda: False, timeout=0.5)
        assert c.cu.state == "idle" and c.cu.plan_panel.mode == "hidden" and "已取消" in c.bar.status.toolTip()
    finally:
        config.clear_all_secrets()


def test_revise_while_still_planning(qapp, tmp_path, monkeypatch):
    from test_qt import pump
    gate = threading.Event()
    c, calls, _ = setup(qapp, tmp_path, monkeypatch, [P1, P2], gate=gate)
    try:
        say(c, "幫我排序再畫圖")
        assert pump(qapp, lambda: len(calls) == 1)             # 第一次已經送出、還沒回來
        say(c, "開始")                                         # 還在想：不會被當成補充
        assert c.cu.extras == [] and "還在想" in c.bar.status.toolTip()
        say(c, "用折線圖")
        assert c.cu.extras == ["用折線圖"]
        assert pump(qapp, lambda: c.cu.state == "confirm")
        gate.set()
        pump(qapp, lambda: False, timeout=0.5)
        assert "折線圖" in c.cu.plan_panel.steps.text()         # 第一次晚到的結果被丟掉
    finally:
        config.clear_all_secrets()


def test_say_start_runs_plan(qapp, tmp_path, monkeypatch):
    from test_qt import pump
    c, calls, inp = setup(qapp, tmp_path, monkeypatch,
                          [P1, ([B(type="text", text="做完了。")], "end_turn")])
    try:
        say(c, "幫我排序")
        assert pump(qapp, lambda: c.cu.state == "confirm")
        say(c, "開始。")
        assert pump(qapp, lambda: c.cu.state == "idle", timeout=10)
        assert c.cu.plan_panel.mode == "result" and len(calls) == 2
        assert "幫我排序" in user_text(calls[1])
    finally:
        config.clear_all_secrets()


def test_cannot_do_sets_status_and_close_resets(qapp, tmp_path, monkeypatch):
    from test_qt import pump
    c, calls, _ = setup(qapp, tmp_path, monkeypatch, [{"summary": "這要輸入密碼", "steps": [], "can_do": False}])
    try:
        say(c, "幫我打開網銀登入")
        assert pump(qapp, lambda: c.cu.plan_panel.mode == "result")
        assert "正在想步驟" not in c.bar.status.toolTip()
        c.cu.plan_panel.btn_cancel.click()
        assert c.bar.status.toolTip().startswith("準備好了")
    finally:
        config.clear_all_secrets()


def test_cli_brain_cancel_and_revise(qapp, tmp_path, monkeypatch):
    """用 claude -p（CLI）列步驟時：取消會讓 CLI 那邊停下來、狀態回到已取消；補充修改會帶著上一版步驟重問。"""
    from test_qt import pump
    from voicecue import cu_cli
    from voicecue.cu_engine import Plan
    c, calls, _ = setup(qapp, tmp_path, monkeypatch, [])
    c.s.brain = "cli"
    seen = []

    def fake_plan_cli(command, model, request, b64, media, excel_text, cancel=None):
        seen.append((request, cancel))
        if len(seen) == 1:
            cancel.wait(5)                          # 模擬 CLI 還在想，直到被取消
            return None, "", "已取消"
        if len(seen) == 2:
            return Plan(summary="排序並畫長條圖", steps=["依一月排序", "畫長條圖"]), "cli-model", ""
        return Plan(summary="排序並畫折線圖", steps=["依一月排序", "畫折線圖"]), "cli-model", ""
    monkeypatch.setattr(cu_cli, "plan_cli", fake_plan_cli)
    try:
        say(c, "幫我排序再畫圖")
        assert pump(qapp, lambda: len(seen) == 1)
        c.cu.plan_panel.btn_cancel.click()
        assert seen[0][1].is_set() and "已取消" in c.bar.status.toolTip()
        pump(qapp, lambda: False, timeout=0.3)
        assert c.cu.state == "idle" and "已取消" in c.bar.status.toolTip()
        say(c, "幫我排序再畫圖")
        assert pump(qapp, lambda: c.cu.state == "confirm")
        say(c, "圖改成折線圖")
        assert pump(qapp, lambda: c.cu.state == "confirm" and len(seen) == 3)
        assert "畫長條圖" in seen[2][0] and "圖改成折線圖" in seen[2][0]
        assert "折線圖" in c.cu.plan_panel.steps.text()
    finally:
        config.clear_all_secrets()
