"""v0.8 會議模式：錄電腦聲音（假的音源）、判斷對方講完、名詞解析、小窗、整套流程。"""
import time
from types import SimpleNamespace

import numpy as np

from voicecue import config, loopback, meeting


class FakeSource:
    """假的喇叭：先 speech 秒有聲音，再一直安靜。每 0.1 秒的區塊只睡 5 毫秒（跑得比真的快 20 倍）。"""

    def __init__(self, speech=1.0, rate=48000, loud=0.2, forever=False):
        self.rate, self.loud, self.forever = rate, loud, forever
        self.left = int(speech * rate)
        self.name = "假喇叭"
        self.t = 0

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, frames):
        time.sleep(0.005)
        n = np.arange(self.t, self.t + frames)
        self.t += frames
        if self.forever or self.left > 0:
            self.left -= frames
            return (self.loud * np.sin(2 * np.pi * 440 * n / self.rate)).astype(np.float32)
        return np.zeros(frames, np.float32)


def wait_for(cond, timeout=5.0):
    t = time.time()
    while time.time() - t < timeout:
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_capture_read_since_tail_stop():
    cap = loopback.LoopbackCapture(source_factory=lambda: FakeSource(forever=True), keep_seconds=5)
    cap.start()
    assert cap.device == "假喇叭"
    assert wait_for(lambda: cap.seconds() >= 3)
    a, cur = cap.read_since(0)
    assert a.size >= 16000 * 2.9 and cur > 0
    b, cur2 = cap.read_since(cur, overlap_seconds=1.0)
    assert cur2 >= cur and b.size >= 16000 * 0.99          # 往前多拿 1 秒
    assert wait_for(lambda: cap.seconds() >= 7)
    full = cap.stop()
    assert not cap.running
    assert 16000 * 4.5 <= full.size <= 16000 * 5.2         # 只留最近 5 秒
    assert not loopback.is_silent(full)


def test_capture_error_is_friendly():
    def broken():
        raise ImportError("No module named 'soundcard'")
    cap = loopback.LoopbackCapture(source_factory=broken)
    try:
        cap.start()
        assert False, "應該要失敗"
    except RuntimeError as e:
        assert "setup-again" in str(e)


def test_speech_end_detector():
    d = loopback.SpeechEndDetector(quiet_seconds=3, wait_seconds=30)
    out = [d.feed(0.0) for _ in range(20)]                  # 2 秒沒人講
    out += [d.feed(0.1) for _ in range(15)]                 # 講 1.5 秒
    out += [d.feed(0.0) for _ in range(29)]                 # 安靜 2.9 秒：還不算
    assert "done" not in out
    assert d.feed(0.0) == "done"                            # 滿 3 秒
    d2 = loopback.SpeechEndDetector(quiet_seconds=3, wait_seconds=5)
    assert [d2.feed(0.0) for _ in range(50)][-1] == "nobody"
    d3 = loopback.SpeechEndDetector(quiet_seconds=3, wait_seconds=5)  # 講話中間的短停頓不算講完
    seq = [0.1] * 10 + [0.0] * 20 + [0.1] * 10 + [0.0] * 10
    assert "done" not in [d3.feed(v) for v in seq]


def test_parse_glossary_formats_and_dedupe():
    seen = {"lora"}
    text = ("1. **RAG**｜檢索增強生成：先查資料再回答\n- LoRA：一種省資源的微調方法\n"
            "5G | 第五代行動通訊\n3.5D 封裝: 把晶片疊起來的封裝\n亂七八糟沒有分隔\n（無）\nRAG｜重複的")
    items = meeting.parse_glossary(text, seen)
    assert [t for t, _ in items] == ["RAG", "5G", "3.5D 封裝"]
    assert items[0][1].startswith("檢索增強生成")
    assert "rag" in seen and "5g" in seen
    assert meeting.parse_glossary("（無）", set()) == []


def test_prompts():
    p = meeting.glossary_prompt("我們用 RAG 做", "前面講了 GPU", ["LoRA"], "FPGA")
    assert "LoRA" in p and "我們用 RAG 做" in p and "FPGA" in p and "JSON" in p
    a = meeting.answer_prompt("請問成本多少", "前文")
    assert "請問成本多少" in a and "可以這樣回" in a and "不要編" in a


def test_meeting_panel(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "settings.json")
    from voicecue.meeting_panel import MeetingPanel
    s = config.Settings.load()
    p = MeetingPanel(s)
    p.show_panel()
    p.add_terms([("RAG", "檢索增強生成")]); p.add_terms([("LoRA", "微調方法")])
    assert p.term_names() == ["RAG", "LoRA"]
    assert p.list.toPlainText().index("LoRA") < p.list.toPlainText().index("RAG")   # 新的在上面
    p.show_recording(); assert "停止" in p.btn_answer.text()
    p.set_recording_time(12, 3); assert "0:12" in p.rec.text()
    p.show_thinking("對方講完了", 12); p.set_heard("請問成本？"); p.append_answer("問題：成本\n")
    p.answer_finished(); assert "成本" in p.answer.text() and "錄問題" in p.btn_answer.text()
    p.move(200, 150); p._save_geometry()
    assert config.Settings.load().meet_panel_geom[:2] == [200, 150]
    p.clear_terms(); assert p.term_names() == []
    p.hide_panel()


def test_settings_meeting_tab_and_defaults(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "settings.json")
    from voicecue.settings_dialog import SettingsDialog
    s = config.Settings.load()
    assert (s.meet_brain, s.meet_interval, s.meet_quiet_seconds, s.meet_hide_from_share) == ("", 15, 3.0, True)
    assert (s.hotkey_meet_answer, s.hotkey_meet_glossary) == ("ctrl+f8", "ctrl+shift+f8")
    d = SettingsDialog(s, ["螢幕A"], [], skills_dir=tmp_path / "sk")
    assert "會議" in [d.tabs.tabText(i) for i in range(d.tabs.count())]
    d.meet_brain.setCurrentIndex(d.meet_brain.findData("local"))
    d.meet_interval.setValue(20); d.meet_quiet.setValue(4.5); d.meet_hide.setChecked(False)
    d.meet_hk_answer.setText("Ctrl+Alt+A")
    d._save()
    s2 = config.Settings.load()
    assert (s2.meet_brain, s2.meet_interval, s2.meet_quiet_seconds, s2.meet_hide_from_share,
            s2.hotkey_meet_answer) == ("local", 20, 4.5, False, "ctrl+alt+a")


def test_controlbar_meeting_button(qapp):
    from voicecue.controlbar import ControlBar
    b = ControlBar()
    hit = []
    b.meetingRequested.connect(lambda: hit.append(1))
    b.btn_meet.click()
    assert hit == [1] and not b.btn_meet.isChecked()       # 點了不會自己變紅，要真的在聽才變
    b.set_meeting(True); assert b.btn_meet.isChecked() and "●" in b.btn_meet.text()
    b.set_meeting(False); assert b.btn_meet.text() == "會議"


class FakeBrain:
    def __init__(self):
        self.prompts = []

    def generate(self, req, on_event, cancel):
        self.prompts.append(req.prompt_override)
        if "專有名詞" in req.prompt_override:
            on_event("text", "RAG｜檢索增強生成，先查資料再回答\nLoRA｜省資源的微調方法\n")
        else:
            on_event("text", "問題：對方問成本多少\n")
            on_event("text", "可以這樣回：目前估計一套約十萬，細節我確認後再回覆您。")
        on_event("done", None)


def test_meeting_full_flow(qapp, tmp_path, monkeypatch):
    """名詞小抄：聽到聲音 → 轉文字 → 列名詞。回答問題：按一下開始 → 對方講完自動停 → 寫出回答。"""
    from test_qt import pump
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "settings.json")
    from voicecue.app import Controller
    c = Controller(qapp)
    c.s.brain = "local"
    assert type(c.make_brain(brain="demo")).__name__ == "DemoBrain"   # 會議可以另外選大腦
    brain = FakeBrain()
    used = []
    monkeypatch.setattr(c, "make_brain", lambda quiet=False, brain=None: (used.append(brain), brain_obj)[1])
    brain_obj = brain
    c.stt = SimpleNamespace(transcribe=lambda a: "我們用 RAG 搭配 LoRA 微調")
    c.stt_ready = True
    c.s.meet_brain = "local"
    c.s.meet_quiet_seconds = 1.0
    sources = {"g": lambda: FakeSource(forever=True), "a": lambda: FakeSource(speech=1.0)}
    real = loopback.LoopbackCapture

    def fake_cap(device="", keep_seconds=0, max_seconds=600, on_level=None):
        kind = "g" if keep_seconds else "a"
        return real(device, keep_seconds=keep_seconds, max_seconds=max_seconds, on_level=on_level,
                    source_factory=sources[kind])
    monkeypatch.setattr(meeting.loopback, "LoopbackCapture", fake_cap)

    m = c.meeting
    c.on_action("meet_glossary")
    assert m.glossary_on and c.bar.btn_meet.isChecked() and m.panel.isVisible()
    assert wait_for(lambda: m.glossary_cap.seconds() >= 3)
    m._tick()
    assert pump(qapp, lambda: len(m.panel.term_names()) == 2, timeout=5)
    assert used[-1] == "local"
    m._tick()                                            # 還沒累積到 2 秒新聲音：不會再問
    c.on_action("meet_glossary")
    assert not m.glossary_on and not c.bar.btn_meet.isChecked()

    c.on_action("meet_answer")
    assert m.answer_state == "recording" and c.bar.btn_meet.isChecked()
    assert pump(qapp, lambda: m.answer_state == "idle", timeout=8)   # 對方講完自動停 → 想好回答
    assert "可以這樣回" in m.panel.answer.text()
    assert "對方說：我們用 RAG" in m.panel.heard.text()
    assert "成本" not in brain.prompts[-1] and "可以這樣回" in brain.prompts[-1]
    assert not c.bar.btn_meet.isChecked()

    c.on_action("meet_answer"); assert m.answer_state == "recording"
    c.on_action("meet_answer")                           # 再按一次：提早停
    assert m.answer_state in ("thinking", "idle")
    assert pump(qapp, lambda: m.answer_state == "idle", timeout=5)
    m.close()
    assert not m.panel.isVisible()


def test_meeting_nothing_heard(qapp, tmp_path, monkeypatch):
    from test_qt import pump
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "settings.json")
    from voicecue.app import Controller
    c = Controller(qapp)
    c.s.meet_wait_seconds = 1
    real = loopback.LoopbackCapture
    monkeypatch.setattr(meeting.loopback, "LoopbackCapture",
                        lambda device="", keep_seconds=0, max_seconds=600, on_level=None:
                        real(device, max_seconds=max_seconds, on_level=on_level,
                             source_factory=lambda: FakeSource(speech=0)))
    c.meeting.toggle_answer()
    assert pump(qapp, lambda: c.meeting.answer_state == "idle", timeout=5)
    assert "沒聽到" in c.meeting.panel.err.text()
