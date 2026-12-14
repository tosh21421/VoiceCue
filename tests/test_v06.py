"""v0.6：技能資料夾、截圖開關與提示框、控制條自己的透明度和隱藏。"""
import json
import time
from pathlib import Path

import pytest

from voicecue import config, skills
from voicecue.brain import BrainRequest
from voicecue.prompts import SYSTEM_RULES, user_text_for

APP_SKILLS = Path(skills.__file__).resolve().parent.parent / "skills"


def _write(p: Path, text: str, enc="utf-8"):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(text.encode(enc))


def test_parse_skill_frontmatter_forms():
    sk = skills.parse_skill_text("---\nname: 客戶簡報\ndescription: 講給客戶聽\ntriggers: [客戶模式, 講給客戶聽]\n"
                                 "style: spoken\n---\n- 先講好處\n", "資料夾名")
    assert (sk.name, sk.description, sk.triggers, sk.style) == ("客戶簡報", "講給客戶聽", ["客戶模式", "講給客戶聽"], "spoken")
    assert sk.body == "- 先講好處"
    sk = skills.parse_skill_text("---\ntriggers:\n  - 甲\n  - 乙\nstyle: 亂寫\n---\n內容", "我的技能")
    assert sk.name == "我的技能" and sk.triggers == ["甲", "乙"] and sk.style == ""
    sk = skills.parse_skill_text("﻿沒有前言，只有內容", "純文字")     # 沒有前言：名字＝檔名、觸發詞＝名字
    assert sk.name == "純文字" and sk.triggers == ["純文字"] and sk.body == "沒有前言，只有內容"


def test_load_skills_folder_rules(tmp_path):
    _write(tmp_path / "口語/SKILL.md", "---\nname: 口語\ntriggers: [口語模式]\n---\n講成一段話")
    _write(tmp_path / "數字.md", "---\ndescription: 看數字\n---\n只講數字")
    _write(tmp_path / "_範本/SKILL.md", "---\nname: 範本\n---\n不該讀")
    _write(tmp_path / "README.md", "說明檔，不是技能")
    _write(tmp_path / "空的/SKILL.md", "---\nname: 空的\n---\n")
    _write(tmp_path / "舊編碼.md", "---\nname: 舊編碼\n---\n中文內容", enc="cp950")
    _write(tmp_path / "重複.md", "---\nname: 口語\n---\n又一個口語")
    found, problems = skills.load_skills(tmp_path)
    assert [s.name for s in found] == ["口語", "數字"]
    text = "；".join(problems)
    assert "空的" in text and "UTF-8" in text and "重複" in text
    assert skills.load_skills(tmp_path / "不存在") == ([], [])


def test_shipped_skills_load_cleanly():
    found, problems = skills.load_skills(APP_SKILLS)
    assert problems == []
    names = {s.name for s in found}
    assert {"口語解說", "給外行人", "數字重點", "問答準備"} <= names and "我的技能" not in names   # _範本 不讀
    assert all(s.description and s.triggers and s.body for s in found)


def test_resolve_skill_by_words_default_and_none(tmp_path):
    a = skills.Skill("口語解說", triggers=["口語解說", "解說"], body="A")
    b = skills.Skill("給外行人", triggers=["給外行人", "講給主管聽"], body="B")
    c = skills.Skill("解說進階", triggers=["進階解說模式"], body="C")
    lst = [a, b, c]
    assert skills.resolve("", "右上角 幫我 口語 解說", lst) is a          # 空白不影響
    assert skills.resolve("", "用進階解說模式講這頁", lst) is c            # 兩個都對上取最長的詞
    assert skills.resolve("給外行人", "右上角補充", lst) is b               # 沒說就用平常套用的
    assert skills.resolve("給外行人", "不用技能，右上角補充", lst) is None  # 說不用就不套
    assert skills.resolve("刪掉的技能", "右上角", lst) is None


def test_prompt_carries_skill_and_truncates():
    assert "這次套用的技能" in SYSTEM_RULES
    long = skills.Skill("長", body="字" * 3000)
    assert len(long.prompt_text()) < 2100 and "省略" in long.prompt_text()
    t = user_text_for(BrainRequest("右上角", skill_name="數字重點", skill_text="只講數字"), False)
    assert "這次套用的技能「數字重點」" in t and "只講數字" in t
    assert "套用的技能" not in user_text_for(BrainRequest("右上角"), False)


def test_settings_migration_and_clamps(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text(json.dumps({"cli_command": "claude", "cli_with_image": False,
                             "bar_transparency": 300, "shot_frame": "亂寫"}), "utf-8")
    s = config.Settings.load(p)
    assert s.send_screenshot is False and s.bar_transparency == config.BAR_TRANSPARENCY_MAX and s.shot_frame == "talk"
    p.write_text(json.dumps({"cli_command": "claude", "cli_with_image": True}), "utf-8")
    assert config.Settings.load(p).send_screenshot is False          # 舊版升上來也預設關
    p.write_text(json.dumps({"cli_command": "claude", "send_screenshot": True}), "utf-8")
    assert config.Settings.load(p).send_screenshot is True
    s = config.Settings.load(tmp_path / "none.json")
    assert not s.send_screenshot and s.shot_frame == "talk" and s.bar_transparency == 0
    assert (s.hotkey_toggle_shot, s.hotkey_toggle_bar) == ("shift+f8", "ctrl+f9")


def test_hotkeys_shift_f8_toggles_not_talk():
    from voicecue.hotkeys import HotkeyMatcher
    got = []
    m = HotkeyMatcher({"talk": "f8", "toggle_shot": "shift+f8", "toggle_bar": "ctrl+f9", "dismiss": "f9"}, got.append)
    m.press("shift"); m.press("f8"); m.release("f8"); m.release("shift")
    m.press("f8"); m.release("f8")
    m.press("ctrl"); m.press("f9"); m.release("f9"); m.release("ctrl")
    assert got == ["toggle_shot", "talk_down", "talk_up", "toggle_bar"]


def _run(c, text):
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


def test_flow_skill_and_screenshot_switch(qapp, tmp_path, monkeypatch):
    """說出觸發詞 → 請求帶技能、風格照技能；截圖關掉 → 就算有舊截圖也不送。"""
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "settings.json")
    from voicecue import brain as brain_mod
    from voicecue.app import Controller
    seen = []
    orig = brain_mod.DemoBrain.generate
    monkeypatch.setattr(brain_mod.DemoBrain, "generate",
                        lambda self, req, on, cancel: (seen.append(req), orig(self, req, on, cancel))[1])
    c = Controller(qapp)
    c.s.brain = "demo"
    assert c.s.send_screenshot is False                              # 預設關
    c.set_screenshot(True)
    assert {"口語解說", "數字重點"} <= {s.name for s in c.skills}
    c.pending_shot = b"\xff\xd8fake"
    _run(c, "第三頁右上角 數字重點")
    assert _pump(qapp, lambda: c.overlay.mode == "content")
    assert seen[-1].skill_name == "數字重點" and "數字" in seen[-1].skill_text
    assert seen[-1].style == "bullets" and seen[-1].screenshot_jpeg == b"\xff\xd8fake"
    c.on_action("toggle_shot")
    assert c.s.send_screenshot is False and c.bar.btn_shot.text() == "截圖 關"
    assert json.loads((tmp_path / "settings.json").read_text("utf-8"))["send_screenshot"] is False
    _run(c, "幫我口語解說這頁")
    assert _pump(qapp, lambda: len(seen) >= 2 and c.overlay.mode == "content")
    assert seen[-1].skill_name == "口語解說" and seen[-1].style == "spoken" and seen[-1].screenshot_jpeg is None
    _run(c, "用條列，口語解說這頁")                                # 話裡直接說條列，蓋過技能的 style
    assert _pump(qapp, lambda: len(seen) >= 3)
    assert seen[-1].style == "bullets"


def test_screenshot_frame_modes(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "settings.json")
    from voicecue.app import Controller
    c = Controller(qapp)
    c.s.send_screenshot = False
    c.set_screenshot(True)                         # 剛打開：閃一下
    assert c.frame.isVisible() and c.bar.btn_shot.isChecked() and c.bar.btn_shot.text() == "截圖 開"
    assert c.frame.geometry() == c.target_screen().geometry()
    c.frame._flash.timeout.emit()
    assert not c.frame.isVisible()                 # talk 模式：閃完就收
    c.s.shot_frame = "always"
    c.apply_frame_mode()
    assert c.frame.isVisible()
    c.frame._flash.timeout.emit()
    assert c.frame.isVisible()                     # always 模式：一直顯示
    c.set_frame_enabled(False)
    assert c.s.shot_frame == "off" and not c.frame.isVisible()
    c.set_frame_enabled(True)
    assert c.s.shot_frame == "always"              # 打開時回到上次的方式
    c.set_screenshot(False)
    assert not c.frame.isVisible() and "截圖 關" == c.bar.btn_shot.text()
    c.frame.close()


def test_controlbar_hide_and_own_transparency(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "settings.json")
    from voicecue.app import Controller
    c = Controller(qapp)
    c.bar.show()
    c.bar.btn_hide.click()
    assert not c.bar.isVisible()
    c.on_action("toggle_bar")
    assert c.bar.isVisible()
    c.bar.set_bar_transparency(40)
    assert abs(c.bar.windowOpacity() - 0.6) < 0.02
    c.bar.set_bar_transparency(999)
    assert abs(c.bar.windowOpacity() - 0.2) < 0.02                  # 最多 80% 透明，免得找不到
    assert c.bar.slider.value() == c.s.transparency                  # 灰框透明度沒被動到
    c.bar.hide()


def test_settings_dialog_skills_bar_and_screenshot(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "settings.json")
    from voicecue.settings_dialog import SettingsDialog
    sk = tmp_path / "skills"
    _write(sk / "客戶簡報/SKILL.md", "---\nname: 客戶簡報\ndescription: 講給客戶聽\ntriggers: [客戶模式]\n---\n先講好處")
    _write(sk / "壞的.md", "---\nname: 壞的\n---\n中文", enc="cp950")
    s = config.Settings.load()
    d = SettingsDialog(s, ["螢幕A"], [], skills_dir=sk)
    assert d.default_skill.findData("客戶簡報") > 0
    assert "客戶模式" in d.skill_info.text() and "讀不了" in d.skill_info.text()
    d.default_skill.setCurrentIndex(d.default_skill.findData("客戶簡報"))
    d.bar_transparency.setValue(30)
    assert d.bar_value.text() == "30%"
    d.bar_hidden_start.setChecked(True)
    d.send_screenshot.setChecked(False)
    d.shot_frame.setCurrentIndex(d.shot_frame.findData("off"))
    _write(sk / "新技能.md", "後來加的")
    d._load_skills(d.default_skill.currentData())                     # 重新讀取不會弄丟選擇
    assert d.default_skill.currentData() == "客戶簡報" and d.default_skill.findData("新技能") > 0
    d._save()
    data = json.loads((tmp_path / "settings.json").read_text("utf-8"))
    assert data["default_skill"] == "客戶簡報" and data["bar_transparency"] == 30 and data["bar_start_hidden"] is True
    assert data["send_screenshot"] is False and data["shot_frame"] == "off"
    s2 = config.Settings.load()
    s2.default_skill = "被刪掉的"
    d2 = SettingsDialog(s2, ["螢幕A"], [], skills_dir=sk)
    assert "找不到" in d2.default_skill.currentText()                 # 技能被刪掉時看得出來
