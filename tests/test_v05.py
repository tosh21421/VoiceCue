"""v0.5：回覆風格（條列／口語）、自訂說話方式、設定頁改版。"""
import json
import time

import pytest

from voicecue import config, style
from voicecue.brain import BrainRequest
from voicecue.prompts import SYSTEM_RULES, user_text_for


@pytest.mark.parametrize("setting,text,want", [
    ("auto", "右上角那塊幫我補充一下", "bullets"),
    ("auto", "幫我把這頁口語化總結一下", "spoken"),
    ("auto", "這張圖在講什麼", "spoken"),
    ("auto", "總結成三點", "bullets"),            # 有說幾點就條列
    ("spoken", "右上角補充", "spoken"),
    ("bullets", "右上角補充", "bullets"),
    ("bullets", "用口語講一下這頁", "spoken"),     # 話裡講的優先於設定
    ("spoken", "條列給我", "bullets"),
    ("亂寫", "右上角", "bullets"),
])
def test_resolve_style(setting, text, want):
    assert style.resolve(setting, text) == want


def test_clean_note_limits_length():
    assert style.clean_note("  語氣  輕鬆\n一點 ") == "語氣 輕鬆 一點"
    assert len(style.clean_note("字" * 999)) == 300


def test_prompt_carries_style_and_note():
    assert "口語" in SYSTEM_RULES and "條列" in SYSTEM_RULES       # 兩種寫法都在固定的系統提示裡（吃得到快取）
    spoken = user_text_for(BrainRequest("總結這頁", style="spoken", style_note="先講結論"), False)
    assert "這次的回覆風格：口語" in spoken and "講者的固定偏好：先講結論" in spoken
    plain = user_text_for(BrainRequest("右上角"), False)
    assert "這次的回覆風格：條列" in plain and "固定偏好" not in plain


def test_overlay_shows_paragraphs_without_bullets():
    from voicecue.overlay import parse_blocks
    blocks = parse_blocks("# 系統架構\n這頁在講資料怎麼流動，每個節點五分鐘回傳一次。\n")
    assert blocks == [("title", "系統架構"), ("para", "這頁在講資料怎麼流動，每個節點五分鐘回傳一次。")]


def _run(qapp, c, text):
    c.req_id += 1
    c.cur = {"t0": time.perf_counter()}
    c.on_transcript(c.req_id, text)


def _pump(qapp, cond, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        qapp.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_flow_sends_style_to_brain(qapp, tmp_path, monkeypatch):
    """整條流程：說「總結一下」→ 送給大腦的請求是口語、帶著自訂說話方式；畫面出現段落而不是條列。"""
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "settings.json")
    from voicecue import brain as brain_mod
    from voicecue.app import Controller
    seen = []
    orig = brain_mod.DemoBrain.generate
    monkeypatch.setattr(brain_mod.DemoBrain, "generate", lambda self, req, on, cancel: (seen.append(req), orig(self, req, on, cancel))[1])
    c = Controller(qapp)
    c.s.brain = "demo"
    c.s.style_note = "語氣輕鬆"
    _run(qapp, c, "幫我總結一下這頁")
    assert _pump(qapp, lambda: c.overlay.mode == "content" and "口語風格" in c.overlay.body)
    assert seen[-1].style == "spoken" and seen[-1].style_note == "語氣輕鬆"
    assert "- " not in c.overlay.body
    c.s.reply_style = "bullets"
    _run(qapp, c, "右上角那塊幫我補充一下")
    assert _pump(qapp, lambda: c.overlay.mode == "content" and "- 這是示範模式" in c.overlay.body)
    assert seen[-1].style == "bullets"


def test_settings_dialog_style_tab_and_layout(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "settings.json")
    from voicecue.settings_dialog import NOTE_LIMIT, SettingsDialog
    s = config.Settings.load()
    assert s.reply_style == "auto" and s.style_note == ""
    d = SettingsDialog(s, ["螢幕A"], [])
    names = [d.tabs.tabText(i) for i in range(d.tabs.count())]
    assert names == ["大腦", "模式", "簡報與畫面", "風格與技能", "語音", "控制條與熱鍵", "computer-use", "會議"]
    # 大腦分頁只顯示目前選的那一種
    d.brain.setCurrentIndex(d.brain.findData("local"))
    assert d.brain_pages.currentWidget().isAncestorOf(d.local_url) and "不出你的電腦" in d.brain_hint.text()
    d.brain.setCurrentIndex(d.brain.findData("cli"))
    assert d.brain_pages.currentWidget().isAncestorOf(d.cli_command)
    # 拖資料夾會跳到「簡報與畫面」
    d.tabs.setCurrentIndex(0)
    d.accept_paths([str(tmp_path)])
    assert d.tabs.tabText(d.tabs.currentIndex()) == "簡報與畫面"
    d.reply_style.setCurrentIndex(d.reply_style.findData("spoken"))
    d.style_note.setPlainText("先講結論" + "字" * 400)
    assert "超過" in d.note_counter.text()
    d._save()
    data = json.loads((tmp_path / "settings.json").read_text("utf-8"))
    assert data["reply_style"] == "spoken" and data["style_note"].startswith("先講結論")
    assert len(data["style_note"]) == NOTE_LIMIT
    d.show(); qapp.processEvents()
    d.grab().save(str(tmp_path / "dlg.png"))
