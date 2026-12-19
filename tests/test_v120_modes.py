"""1.2.0：自訂模式（翻譯、研討會、自己加的模式）。"""
import json
import time
from datetime import datetime

import numpy as np
import pytest

from voicecue import config, loopback
from voicecue import modes as M
from voicecue.hotkeys import HotkeyMatcher


# ---------------------------------------------------------------- 純邏輯
def test_default_modes_and_normalize():
    s = config.Settings()
    ms = M.normalize([], s)
    assert [m.builtin for m in ms] == ["cue", "translate", "seminar"]
    cue, tr, se = ms
    assert (cue.trigger, cue.source, cue.action) == ("hold", "mic", "cue")
    assert (tr.source, tr.output, tr.stt_lang, tr.target_lang) == ("speaker", "subtitle", "auto", "繁體中文")
    assert (se.source, se.output, se.save_log) == ("mic", "panel", True)
    assert not cue.deletable and not tr.deletable
    # 壞資料也不會讓程式掛掉；內建一定補回來；重複 id 會換掉
    bad = [{"id": "x", "name": "A", "action": "cue", "trigger": "weird", "quiet_seconds": "abc"},
           {"id": "x", "name": "B"}, "垃圾", {"builtin": "cue", "trigger": "toggle", "source": "speaker"}]
    ms = M.normalize(bad, s)
    ids = [m.id for m in ms]
    assert len(ids) == len(set(ids))
    a = next(m for m in ms if m.name == "A")
    assert a.action == "custom" and a.trigger in dict(M.TRIGGERS) and 0.2 <= a.quiet_seconds <= 5
    cue = next(m for m in ms if m.builtin == "cue")
    assert (cue.trigger, cue.source) == ("hold", "mic")
    assert {m.builtin for m in ms} >= {"cue", "translate", "seminar"}


def test_settings_roundtrip_and_cue_sync(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "settings.json")
    s = config.Settings.load()
    assert [m["builtin"] for m in s.modes][:3] == ["cue", "translate", "seminar"]
    s.hotkey_talk, s.mic_device = "f9", "USB 音效卡"
    custom = M.Mode(id="m1", name="台下提問", action="notes", source="mic", device="第二支麥克風",
                    trigger="schedule", start_time="13:30", end_time="15:00", days=[0, 2])
    s.modes = s.modes + [custom.to_dict()]
    s.sync_modes()
    s.save()
    s2 = config.Settings.load()
    ms = M.normalize(s2.modes, s2)
    cue = next(m for m in ms if m.builtin == "cue")
    assert (cue.hotkey, cue.device) == ("f9", "USB 音效卡")
    m1 = next(m for m in ms if m.id == "m1")
    assert (m1.device, m1.start_time, m1.days) == ("第二支麥克風", "13:30", [0, 2])


def test_schedule_window_and_weekdays():
    m = M.Mode(id="a", name="a", trigger="schedule", start_time="09:00", end_time="10:30", days=[])
    assert M.in_schedule(m, datetime(2026, 12, 18, 9, 0))
    assert M.in_schedule(m, datetime(2026, 12, 18, 10, 29))
    assert not M.in_schedule(m, datetime(2026, 12, 18, 10, 30))
    night = M.Mode(id="b", name="b", trigger="schedule", start_time="23:00", end_time="01:00", days=[4])
    assert M.in_schedule(night, datetime(2026, 12, 18, 23, 30))      # 星期五晚上
    assert M.in_schedule(night, datetime(2026, 12, 19, 0, 30))       # 跨到星期六凌晨，算星期五那一段
    assert not M.in_schedule(night, datetime(2026, 12, 19, 23, 30))  # 星期六晚上不算
    assert "13:30" in M.describe_trigger(M.Mode(id="c", name="c", trigger="schedule", start_time="13:30"))


def test_hotkey_conflicts_and_unique_name():
    ms = [M.Mode(id="a", name="翻譯", hotkey="ctrl+alt+t", trigger="toggle"),
          M.Mode(id="b", name="研討會", hotkey="Ctrl+Alt+T", trigger="toggle")]
    msg = M.hotkey_conflicts(ms, {"顯示/隱藏": "ctrl+alt+h"})
    assert msg and "翻譯" in msg[0] and "研討會" in msg[0]
    assert M.hotkey_conflicts([M.Mode(id="c", name="x", hotkey="ctrl+alt+h", trigger="toggle")],
                              {"顯示/隱藏": "ctrl+alt+h"})
    assert M.unique_name("翻譯", ms) != "翻譯"


def test_segmenter_cuts_on_pause_and_max_length():
    seg = M.Segmenter(quiet_seconds=0.5, max_seconds=3.0)
    cuts = []
    for lv in [0.0] * 5 + [0.2] * 10 + [0.0] * 6:     # 0.5 秒安靜、1 秒講話、停 0.6 秒
        c = seg.feed(lv)
        if c:
            cuts.append(c)
    assert len(cuts) == 1
    a, b = cuts[0]
    assert a == pytest.approx(0.2) and b == pytest.approx(2.0)   # 往前多留 0.3 秒
    seg = M.Segmenter(quiet_seconds=0.5, max_seconds=3.0)
    cuts = [c for c in (seg.feed(0.2) for _ in range(70)) if c]   # 一直講 7 秒
    assert len(cuts) == 2 and all(b - a <= 3.0 + 1e-6 for a, b in cuts)
    assert seg.flush() is not None          # 停止時把剩下那段交出來
    seg = M.Segmenter()
    for lv in [0.2, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]:   # 太短的雜音不算
        assert seg.feed(lv) is None


def test_prompts_and_parsers():
    tr = M.Mode(id="t", name="翻譯", action="translate", target_lang="繁體中文")
    p = M.build_prompt(tr, "Good morning everyone", "前文")
    assert "繁體中文" in p and "Good morning everyone" in p and "JSON" in p
    assert M.build_prompt(M.Mode(id="n", name="n", action="notes"), "x") is None
    cu = M.Mode(id="c", name="c", action="custom", instruction="列出待辦")
    assert "列出待辦" in M.build_prompt(cu, "明天交報告")
    assert M.clean_translation("翻譯：「大家早安」") == "大家早安"
    info = M.parse_seminar("問題：這個晶片的功耗多少？\n摘要：問功耗\n可以回答的重點：\n- 0.5 W\n- 比 GPU 低十倍")
    assert info["is_question"] and info["question"].startswith("這個晶片") and info["points"] == ["0.5 W", "比 GPU 低十倍"]
    assert M.parse_seminar("重點：\n1. 3.3 V 供電\n2) 12 個節點")["points"] == ["3.3 V 供電", "12 個節點"]
    assert M.parse_seminar("重點：\n3.3 V 就夠")["points"] == ["3.3 V 就夠"]
    assert not M.parse_seminar("問題：（不是問題）\n摘要：講者自我介紹")["is_question"]


def test_mode_log_writes_markdown(tmp_path):
    lg = M.ModeLog(tmp_path, "研討會/下午")
    p = lg.write("請問功耗多少", "**問題**：功耗？", when=datetime(2026, 12, 18, 14, 3, 5), title="問題")
    assert p.parent.name == "研討會_下午" and p.name == "2026-12-18.md"
    lg.write("第二段", when=datetime(2026, 12, 18, 14, 5, 0))
    t = p.read_text("utf-8")
    assert t.startswith("# 研討會/下午") and "## 14:03:05　問題" in t and "聽到：第二段" in t


def test_hotkey_matcher_several_holds():
    got = []
    hm = HotkeyMatcher({"talk": "f8", "mode:x": "ctrl+alt+q", "mode:y": "ctrl+alt+t"}, got.append,
                       hold_action=["talk", "mode:x"])
    hm.press("f8"); hm.release("f8")
    hm.press("ctrl"); hm.press("alt"); hm.press("q"); hm.release("q"); hm.release("alt"); hm.release("ctrl")
    hm.press("ctrl"); hm.press("alt"); hm.press("t"); hm.release("t"); hm.release("alt"); hm.release("ctrl")
    assert got == ["talk_down", "talk_up", "mode:x_down", "mode:x_up", "mode:y"]
    bad = HotkeyMatcher({"talk": "f8", "mode:z": "hyper+q"}, got.append)
    assert "mode:z" in bad.bad


# ---------------------------------------------------------------- 控制（假的麥克風、語音、大腦）
class FakeSource:
    def __init__(self, speech=1.0, rate=48000, loud=0.2):
        self.rate, self.loud, self.left, self.t, self.name = rate, loud, int(speech * rate), 0, "假麥克風"

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, frames):
        time.sleep(0.005)
        n = np.arange(self.t, self.t + frames)
        self.t += frames
        if self.left > 0:
            self.left -= frames
            return (self.loud * np.sin(2 * np.pi * 440 * n / self.rate)).astype(np.float32)
        return np.zeros(frames, np.float32)


class FakeSTT:
    def __init__(self, text="Is this chip low power?"):
        self.text, self.langs = text, []

    def transcribe(self, audio, language="zh"):
        self.langs.append(language)
        return self.text


class FakeBrain:
    def __init__(self, reply):
        self.reply, self.prompts = reply, []

    def generate(self, req, ev, cancel):
        self.prompts.append(req.prompt_override)
        ev("text", self.reply)


class FakeBar:
    def __init__(self):
        self.status, self.running = "", []

    def set_status(self, t):
        self.status = t

    def set_modes_running(self, names):
        self.running = list(names)


class FakeApp:
    def __init__(self, s, reply="這顆晶片省電嗎？", text="Is this chip low power?"):
        self.s, self.bar, self.deck = s, FakeBar(), None
        self.stt, self.stt_ready = FakeSTT(text), True
        self.brain = FakeBrain(reply)
        self.brains_used = []

    def make_brain(self, quiet=False, brain=None):
        self.brains_used.append(brain)
        return self.brain


def wait_for(qapp, cond, timeout=6.0):
    end = time.time() + timeout
    while time.time() < end:
        qapp.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def ctl_env(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "settings.json")
    from voicecue.mode_controller import ModeController
    s = config.Settings.load()
    made = []

    def capture(mode, on_level):
        cap = loopback.LoopbackCapture(source_factory=lambda: FakeSource(speech=1.0), keep_seconds=60,
                                       on_level=on_level)
        made.append((mode.id, cap))
        return cap

    def build(reply="這顆晶片省電嗎？", text="Is this chip low power?"):
        app = FakeApp(s, reply, text)
        c = ModeController(app, capture_factory=capture)
        c.log_root = tmp_path / "logs"
        return app, c

    yield s, build, made


def test_translate_mode_end_to_end(qapp, ctl_env):
    s, build, made = ctl_env
    app, c = build()
    tr = next(m for m in c.modes() if m.builtin == "translate")
    assert c.start(tr.id)
    assert app.bar.running == [tr.name]
    sub = c.subtitles[tr.id]
    assert sub.isVisible()
    assert wait_for(qapp, lambda: sub.lines), "停頓後應該翻譯出一句"
    assert sub.lines[-1][0] == "這顆晶片省電嗎？"
    assert app.stt.langs[0] == "auto"
    assert "繁體中文" in app.brain.prompts[0] and "Is this chip low power?" in app.brain.prompts[0]
    c.stop(tr.id, manual=True)
    assert app.bar.running == [] and not c.running(tr.id)
    c.shutdown()


def test_seminar_mode_panel_and_log(qapp, ctl_env):
    s, build, made = ctl_env
    reply = "問題：這顆晶片的功耗多少？\n摘要：問功耗\n可以回答的重點：\n- 0.5 W\n- 比 GPU 低"
    app, c = build(reply=reply, text="請問這顆晶片的功耗多少")
    se = next(m for m in c.modes() if m.builtin == "seminar")
    assert c.start(se.id)
    p = c.panels[se.id]
    assert wait_for(qapp, lambda: "問題 1" in p.text())
    assert "0.5 W" in p.text() and "❓" in app.bar.status
    c.stop(se.id)
    logs = list((c.log_root / M.safe_name(se.name)).glob("*.md"))
    assert wait_for(qapp, lambda: logs or list((c.log_root / M.safe_name(se.name)).glob("*.md")))
    logs = list((c.log_root / M.safe_name(se.name)).glob("*.md"))
    assert "功耗" in logs[0].read_text("utf-8")
    c.shutdown()


def test_custom_notes_hold_mode(qapp, ctl_env):
    s, build, made = ctl_env
    s.modes = s.modes + [M.Mode(id="n1", name="只記文字", action="notes", trigger="hold",
                                hotkey="ctrl+alt+n", output="panel").to_dict()]
    app, c = build(text="記一下明天三點開會")
    binds, holds = c.hotkey_bindings()
    assert binds["mode:n1"] == "ctrl+alt+n" and holds == ["mode:n1"]
    assert "mode:cue" not in binds                       # 內建簡報補充還是走原本的 F8
    assert c.on_action("mode:n1_down") and c.running("n1")
    time.sleep(0.6)
    assert c.on_action("mode:n1_up") and not c.running("n1")
    p = c.panels["n1"]
    assert wait_for(qapp, lambda: "明天三點開會" in p.text())
    assert app.brain.prompts == []                        # 只記文字不用大腦
    assert not c.on_action("talk_down")
    c.shutdown()


def test_schedule_starts_and_stops(qapp, ctl_env):
    s, build, made = ctl_env
    s.modes = s.modes + [M.Mode(id="sch", name="下午場", action="notes", trigger="schedule",
                                start_time="13:00", end_time="14:00", output="panel").to_dict()]
    app, c = build()
    c.check_schedule(datetime(2026, 12, 18, 12, 59))
    assert not c.running("sch")
    c.check_schedule(datetime(2026, 12, 18, 13, 0))
    assert c.running("sch") and c.runs["sch"].by_schedule
    # 時間內手動關掉：這段時間不再自動打開
    c.toggle("sch")
    assert not c.running("sch")
    c.check_schedule(datetime(2026, 12, 18, 13, 10))
    assert not c.running("sch")
    c.check_schedule(datetime(2026, 12, 18, 14, 0))       # 時段過了，手動關掉的記號清掉
    c.check_schedule(datetime(2026, 12, 18, 13, 5))       # 隔一段時間又進入時段
    assert c.running("sch")
    c.check_schedule(datetime(2026, 12, 18, 14, 0))
    assert not c.running("sch") and "自動停止" in c.panels["sch"].status.text()
    c.shutdown()


def test_disabled_mode_does_not_start(qapp, ctl_env):
    s, build, made = ctl_env
    ms = M.normalize(s.modes, s)
    for m in ms:
        if m.builtin == "translate":
            m.enabled = False
    s.modes = [m.to_dict() for m in ms]
    app, c = build()
    assert not c.start("translate") and "關著" in app.bar.status
    assert "mode:translate" not in c.hotkey_bindings()[0]
    c.shutdown()


def test_start_failure_is_shown(qapp, ctl_env, monkeypatch):
    s, build, made = ctl_env
    app, c = build()

    def boom(mode, on_level):
        raise RuntimeError("找不到這支麥克風：第二支")
    c.capture_factory = boom
    assert not c.start("seminar")
    assert "找不到" in app.bar.status and "找不到" in c.panels["seminar"].status.text()
    c.shutdown()


# ---------------------------------------------------------------- 畫面
def test_subtitle_overlay_place_and_push(qapp):
    from PySide6.QtCore import QRect
    from voicecue.mode_controller import SubtitleOverlay
    o = SubtitleOverlay("Noto Sans CJK TC", max_lines=2)
    o.place(QRect(0, 0, 1000, 500), [0.1, 0.7, 0.8, 0.2])
    assert (o.x(), o.y(), o.width(), o.height()) == (100, 350, 800, 100)
    for t in ["一", "二", "三"]:
        o.push(t)
    assert [ln[0] for ln in o.lines] == ["二", "三"]
    o.grab()          # 畫得出來不會掛


def test_region_picker_returns_fraction(qapp):
    from PySide6.QtCore import QRect
    from voicecue.mode_controller import RegionPicker
    rp = RegionPicker(QRect(0, 0, 1000, 500), [0.2, 0.6, 0.6, 0.3])
    r = rp.current()
    assert r == pytest.approx([0.2, 0.6, 0.6, 0.3], abs=0.01)


def test_modes_tab_add_copy_delete_and_save(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "settings.json")
    from voicecue.modes_tab import ModesTab
    s = config.Settings.load()
    tab = ModesTab(s, ["內建麥克風", "USB 音效卡"], ["喇叭"], ["螢幕A"], [("cli", "本機 CLI")])
    n0 = tab.list.count()
    assert n0 == 3
    tab.list.setCurrentRow(1)                      # 翻譯
    assert not tab.delete_mode(confirm=False)      # 內建的不能刪
    m = tab.add_mode()
    assert tab.list.count() == 4 and m.action == "custom"
    tab.name.setText("台下提問")
    tab.source.setCurrentIndex(tab.source.findText("🎙 USB 音效卡"))
    tab.trigger.setCurrentIndex(tab.trigger.findData("schedule"))
    from PySide6.QtCore import QTime
    tab.t_start.setTime(QTime(13, 30)); tab.t_end.setTime(QTime(15, 0))
    tab.action.setCurrentIndex(tab.action.findData("notes"))
    cp = tab.copy_mode()
    assert cp.name != "台下提問" and tab.list.count() == 5
    assert tab.delete_mode(confirm=False) and tab.list.count() == 4
    res = M.normalize(tab.result(), s)
    mine = next(x for x in res if x.name == "台下提問")
    assert (mine.source, mine.device, mine.trigger, mine.start_time, mine.end_time, mine.action) == \
        ("mic", "USB 音效卡", "schedule", "13:30", "15:00", "notes")
    # 改內建簡報補充的熱鍵＝改原本的 F8 設定
    tab.list.setCurrentRow(0)
    tab.hotkey.setText("F9")
    hk, dev = tab.cue_changes()
    assert hk == "f9"


def test_settings_dialog_saves_modes(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "settings.json")
    from voicecue.settings_dialog import SettingsDialog
    s = config.Settings.load()
    d = SettingsDialog(s, ["螢幕A"], [])
    d.select_tab("模式")
    assert d.tabs.tabText(d.tabs.currentIndex()) == "模式"
    d.modes_tab.add_mode()
    d.modes_tab.name.setText("我的模式")
    d._save()
    data = json.loads((tmp_path / "settings.json").read_text("utf-8"))
    assert any(m["name"] == "我的模式" for m in data["modes"])


def test_choice_group_works_like_combo(qapp):
    from voicecue.modes_tab import ChoiceGroup
    g = ChoiceGroup(3)
    seen = []
    g.currentIndexChanged.connect(seen.append)
    g.addItem("✋ 按住才聽", "hold", "放開就處理")
    g.addItem("⏯ 按一下開始", "toggle")
    assert g.count() == 2 and g.currentIndex() == -1 and g.currentData() is None
    g.setCurrentIndex(g.findData("toggle"))
    assert g.currentData() == "toggle" and seen == [1] and g.buttons[1].isChecked()
    g.buttons[0].click()                      # 使用者按按鈕
    assert g.currentData() == "hold" and seen == [1, 0]
    g.setItemEnabled(1, False)
    assert not g.buttons[1].isEnabled()
    assert g.findData("nope") == -1
    g.clear()
    assert g.count() == 0 and g.currentIndex() == -1


def test_hotkey_edit_captures_combo(qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtCore import QEvent
    from voicecue.modes_tab import HotkeyEdit
    e = HotkeyEdit()
    def press(key, mods=Qt.NoModifier, text=""):
        e.keyPressEvent(QKeyEvent(QEvent.KeyPress, key, mods, text))
    press(Qt.Key_T, Qt.ControlModifier | Qt.AltModifier)
    assert e.text() == "ctrl+alt+t"
    press(Qt.Key_F7)
    assert e.text() == "f7"
    press(Qt.Key_F8, Qt.ShiftModifier)
    assert e.text() == "shift+f8"
    press(Qt.Key_Backspace)
    assert e.text() == ""
    assert HotkeyEdit.combo_name(Qt.Key_Q, Qt.NoModifier) == ""    # 單獨字母不當熱鍵
    e.setText("ctrl+f9")                                          # 也可以直接填
    assert e.text() == "ctrl+f9"


def test_modes_tab_steps_follow_choice(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "settings.json")
    from voicecue.modes_tab import ModesTab
    s = config.Settings.load()
    tab = ModesTab(s, ["內建麥克風", "USB 音效卡"], ["喇叭"], ["螢幕A"], [("cli", "本機 CLI")])
    tab.show()
    # 內建簡報補充：只能麥克風、只能按住、沒有「結果放哪」
    tab.list.setCurrentRow(0)
    assert not tab.source_kind.buttons[1].isEnabled()
    assert [b.isEnabled() for b in tab.trigger.buttons] == [True, False, False]
    assert tab.step_out.isHidden() and tab.more_btn.isHidden()
    assert all(t.startswith("🎙") for t in tab.source_choices())
    # 新模式：按「電腦聲音」，下拉只剩喇叭，裝置跟著換
    m = tab.add_mode()
    tab.source_kind.buttons[1].click()
    assert m.source == "speaker" and all(t.startswith("🔊") for t in tab.source_choices())
    tab.source_kind.buttons[0].click()
    assert m.source == "mic"
    # 翻譯 + 字幕：出現目標語言、字幕範圍；流程列講得出來
    tab.action.buttons[tab.action.findData("translate")].click()
    tab.output.buttons[tab.output.findData("subtitle")].click()
    assert m.action == "translate" and m.output == "subtitle"
    assert not tab.target_row.isHidden() and not tab.rect_row.isHidden() and tab.instruction_row.isHidden()
    assert "翻成繁體中文" in tab.flow_text() and "字幕" in tab.flow_text()
    # 研討會固定放小窗
    tab.action.buttons[tab.action.findData("seminar")].click()
    assert not tab.output.buttons[tab.output.findData("subtitle")].isEnabled()
    assert tab.rect_row.isHidden()
    # 排時間才出現時間和星期
    assert tab.time_row.isHidden()
    tab.trigger.buttons[tab.trigger.findData("schedule")].click()
    assert m.trigger == "schedule" and not tab.time_row.isHidden() and not tab.day_row.isHidden()
    assert "自動" in tab.flow_text()
    # 進階設定預設收起來
    assert tab.more.isHidden()
    tab.more_btn.click()
    assert not tab.more.isHidden()
    # 改名字，清單跟著變
    tab.name.setText("台下提問")
    assert "台下提問" in tab.list.currentItem().text()
