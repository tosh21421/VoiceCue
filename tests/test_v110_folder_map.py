"""1.1.0：資料夾目錄（本機）、檔案改了自動重讀、AI 一句話摘要。"""
import os
import threading
import time

from voicecue import config, kb_summary
from voicecue.brain import BrainRequest
from voicecue.kb import KnowledgeBase, outline
from voicecue.prompts import keyword_prompt, user_text_for
from voicecue.search_intent import parse_search


def _demo(root):
    (root / "計畫").mkdir(parents=True)
    (root / "紀錄").mkdir()
    (root / "計畫" / "預算.md").write_text(
        "# 開店預算\n\n## 裝潢\n吧台和燈具，裝潢總額三十萬。\n\n## 設備\n咖啡機二十二萬，咖啡機選雙鍋爐。\n", encoding="utf-8")
    (root / "紀錄" / "供應商會議.txt").write_text(
        "跟兩家咖啡豆供應商開會\n山嵐烘豆每公斤 680 元，山嵐每週二送貨。北港每公斤 620 元。\n", encoding="utf-8")
    (root / "排班.py").write_text('"""依照來客預估排班。"""\n\ndef staff_needed(cups):\n    return 1\n\n'
                                 'class Schedule:\n    pass\n', encoding="utf-8")
    (root / "來客.csv").write_text("日期,來客數\n2026-11-01,80\n", encoding="utf-8")
    return root


def _kb(tmp_path, root):
    kb = KnowledgeBase(tmp_path / "cache")
    kb.build([str(root)])
    return kb


def test_outline_per_type():
    from voicecue.documents import Unit
    assert outline(".md", [Unit("段落 1", "", "# 標題一\n文字\n## 小標甲\n## 小標乙")]) == ("標題一", ["小標甲", "小標乙"])
    t, h = outline(".py", [Unit("段落 1", "", '"""做排班。"""\ndef a():\n  pass\nclass B:\n  pass')])
    assert t == "做排班。" and h == ["a", "B"]
    assert outline(".csv", [Unit("第 1 格", "", "日期,來客數\n1,2")])[0] == "欄位：日期,來客數"
    assert outline(".pptx", [Unit("第 1 張", "開幕活動", ""), Unit("第 2 張", "集點卡", "")]) == ("開幕活動", ["集點卡"])


def test_folder_map_lists_every_file(tmp_path):
    root = _demo(tmp_path / "示範")
    kb = _kb(tmp_path, root)
    m = kb.folder_map()
    assert m.startswith("資料夾目錄（共 4 個檔")
    assert "示範/計畫/預算.md｜標題：開店預算｜小標：裝潢、設備" in m
    assert "咖啡機" in m                                  # 關鍵詞
    assert "小標：staff_needed、Schedule" in m
    assert "欄位：日期,來客數" in m
    # 有問題時，相關的檔排前面
    first = kb.folder_map(query="咖啡豆 供應商").splitlines()[1]
    assert "供應商會議.txt" in first


def test_folder_map_truncates(tmp_path):
    root = tmp_path / "多"
    root.mkdir()
    for i in range(60):
        (root / f"筆記{i:02d}.md").write_text(f"# 第 {i} 份筆記\n內容 {i}\n", encoding="utf-8")
    kb = _kb(tmp_path, root)
    m = kb.folder_map(max_chars=600)
    assert len(m) < 700 and "還有" in m and "個檔沒列出來" in m


def test_changes_only_rereads_changed(tmp_path, monkeypatch):
    root = _demo(tmp_path / "示範")
    kb = _kb(tmp_path, root)
    assert kb.changes() == (0, 0, 0) and not kb.needs_rebuild()
    f = root / "計畫" / "預算.md"
    f.write_text(f.read_text(encoding="utf-8") + "\n## 新的一節\n多一段。\n", encoding="utf-8")
    os.utime(f, (time.time() + 5, time.time() + 5))
    (root / "新檔.txt").write_text("新的檔", encoding="utf-8")
    (root / "來客.csv").unlink()
    assert kb.changes() == (1, 1, 1) and kb.needs_rebuild()
    from voicecue import kb as kb_mod
    calls = []
    orig = kb_mod.extract_units
    monkeypatch.setattr(kb_mod, "extract_units", lambda p: (calls.append(p.name), orig(p))[1])
    kb.build([str(root)])
    assert sorted(calls) == sorted(["預算.md", "新檔.txt"])     # 沒改過的檔走快取
    assert "新的一節" in kb.folder_map() and kb.changes() == (0, 0, 0)


def test_overview_intent():
    folders = ["C:/資料/示範"]
    for t in ["資料夾裡有什麼", "哪個檔有講咖啡豆的價格", "哪一份提到集點卡"]:
        it = parse_search(t, folders)
        assert it.folder and it.overview, t
    it = parse_search("幫我在資料夾找預算", folders)
    assert it.folder and not it.overview
    # 沒設定資料夾時，「哪份」不會被當成要查資料夾
    assert not parse_search("這頁是哪份報告的", []).folder


def test_prompt_includes_map_when_overview_or_nothing_found():
    it = parse_search("資料夾裡有什麼", ["C:/示範"])
    text = user_text_for(BrainRequest("資料夾裡有什麼", intent=it, folder_map="資料夾目錄（共 2 個檔）\n- a.md"), False)
    assert "資料夾目錄（共 2 個檔）" in text and "根據目錄回答" in text
    it2 = parse_search("幫我在資料夾找咖啡機", ["C:/示範"])
    text2 = user_text_for(BrainRequest("幫我在資料夾找咖啡機", intent=it2, folder_map="資料夾目錄（共 2 個檔）"), False)
    assert "關鍵字沒找到相關段落" in text2 and "未讀全文" in text2
    # 有找到段落、又不是問總覽：不附目錄（維持原本的流程）
    from voicecue.kb import Hit
    text3 = user_text_for(BrainRequest("找咖啡機", intent=it2, sources=[Hit("C:/a.md", "段落 1", "咖啡機", 1.0)]), False)
    assert "資料夾目錄" not in text3 and "[1] a.md" in text3
    assert "資料夾目錄（參考用" in keyword_prompt("找相關資料", None, "", False, "資料夾目錄（共 1 個檔）")


class FakeBrain:
    def __init__(self, answer=None, error=None):
        self.prompts = []
        self.answer = answer
        self.error = error

    def generate(self, req, on_event, cancel):
        self.prompts.append(req.prompt_override)
        if self.error:
            on_event("error", self.error)
            return
        n = req.prompt_override.count("\n[")
        text = self.answer if self.answer is not None else "\n".join(f"{i}｜第 {i} 個檔的摘要" for i in range(1, n + 1))
        for piece in (text[:5], text[5:]):
            on_event("text", piece)
        on_event("done", None)


def test_parse_batch():
    got = kb_summary.parse_batch("1｜咖啡店預算\n2. 供應商比價\n[3] 排班程式\n亂七八糟\n9｜超出", 3)
    assert got == {1: "咖啡店預算", 2: "供應商比價", 3: "排班程式"}


def test_summaries_written_searchable_and_redone_only_when_changed(tmp_path):
    root = _demo(tmp_path / "示範")
    store = kb_summary.SummaryStore(tmp_path / "cache")
    kb = KnowledgeBase(tmp_path / "cache")
    kb.summary_lookup = store.get
    kb.build([str(root)])
    items = kb_summary.pending(kb, store)
    assert len(items) == 4
    brain = FakeBrain()
    done, err = kb_summary.summarize(kb, store, brain, items, threading.Event())
    assert (done, err) == (4, "") and len(brain.prompts) == 1
    assert "開頭內容" in brain.prompts[0] and "示範/計畫/預算.md" in brain.prompts[0]
    assert (tmp_path / "cache" / "summaries.json").exists()
    kb.build([str(root)])
    assert "摘要：第" in kb.folder_map()
    hits = kb.search("第 1 個檔的摘要")
    assert any(h.where == "AI 摘要" for h in hits)
    assert kb_summary.pending(kb, store) == []
    # 改一個檔：只有那個檔要重寫摘要
    f = root / "排班.py"
    f.write_text(f.read_text(encoding="utf-8") + "\n# 改過\n", encoding="utf-8")
    kb.build([str(root)])
    assert [i.name for i in kb_summary.pending(kb, store)] == ["排班.py"]


def test_summaries_stop_on_brain_error_without_marking(tmp_path):
    root = _demo(tmp_path / "示範")
    store = kb_summary.SummaryStore(tmp_path / "cache")
    kb = _kb(tmp_path, root)
    done, err = kb_summary.summarize(kb, store, FakeBrain(error="連不上"), kb_summary.pending(kb, store),
                                     threading.Event())
    assert done == 0 and "連不上" in err
    assert len(kb_summary.pending(kb, store)) == 4            # 沒標記，下次還會補
    done, err = kb_summary.summarize(kb, store, FakeBrain(answer="我不懂"), kb_summary.pending(kb, store),
                                     threading.Event())
    assert done == 0 and "沒照格式" in err


def _controller(qapp, tmp_path, monkeypatch, root):
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "settings.json")
    from voicecue.app import Controller
    c = Controller(qapp)
    c.kb = KnowledgeBase(tmp_path / "cache")
    c.summary_store = kb_summary.SummaryStore(tmp_path / "cache")
    c.kb.summary_lookup = c.summary_store.get
    c.s.kb_folders = [str(root)]
    c.kb.build([str(root)])
    return c


def test_flow_overview_question_sends_folder_map(qapp, tmp_path, monkeypatch):
    from tests.test_v05 import _pump, _run
    from voicecue import brain as brain_mod
    root = _demo(tmp_path / "示範")
    c = _controller(qapp, tmp_path, monkeypatch, root)
    c.s.brain = "demo"
    seen = []
    # 只記下送出的請求、立刻結束（不留背景執行緒到下一個測試）
    monkeypatch.setattr(brain_mod.DemoBrain, "generate",
                        lambda self, req, on, cancel: (seen.append(req), on("text", "好"))[1])
    _run(qapp, c, "示範資料夾裡有什麼")
    assert _pump(qapp, lambda: bool(seen))
    assert seen[-1].folder_map.startswith("資料夾目錄（共 4 個檔")
    # 一般搜尋找得到段落：不附目錄
    _run(qapp, c, "幫我在資料夾找山嵐烘豆每公斤多少")
    assert _pump(qapp, lambda: len(seen) >= 2)
    assert seen[-1].sources and seen[-1].folder_map == ""
    # 關鍵字找不到：附上目錄
    _run(qapp, c, "幫我在資料夾找停車位規劃")
    assert _pump(qapp, lambda: len(seen) >= 3)
    assert not seen[-1].sources and "資料夾目錄" in seen[-1].folder_map


def test_summary_asks_once_then_runs(qapp, tmp_path, monkeypatch):
    from tests.test_v05 import _pump
    root = _demo(tmp_path / "示範")
    c = _controller(qapp, tmp_path, monkeypatch, root)
    assert c.s.kb_summary_enabled is True and c.s.kb_summary_confirmed is False   # 預設開，但還沒問過
    c.s.brain = "local"
    fake = FakeBrain()
    monkeypatch.setattr(c, "make_brain", lambda quiet=False, brain=None: fake)
    monkeypatch.setattr(c, "index_kb", lambda: None)
    c.maybe_summarize()
    assert c.summary_box is None and not fake.prompts           # 還沒 start() 不做
    c.started = True
    c.maybe_summarize()
    box = c.summary_box
    assert box is not None and "4 個檔" in box.text() and "模型：" in box.informativeText()
    assert not fake.prompts                                       # 還沒按，不會送出
    box.checkBox().setChecked(True)
    box.buttons()[0].click()                                      # 寫摘要
    assert _pump(qapp, lambda: not c.summary_running and len(fake.prompts) == 1)
    assert c.s.kb_summary_confirmed is True
    assert config.Settings.load().kb_summary_confirmed is True
    assert kb_summary.pending(c.kb, c.summary_store) == []


def test_summary_off_button_and_settings(qapp, tmp_path, monkeypatch):
    root = _demo(tmp_path / "示範")
    c = _controller(qapp, tmp_path, monkeypatch, root)
    c.started = True
    c.s.brain = "local"
    monkeypatch.setattr(c, "make_brain", lambda quiet=False, brain=None: FakeBrain())
    c.maybe_summarize()
    [b for b in c.summary_box.buttons() if b.text() == "關掉 AI 摘要"][0].click()
    assert c.s.kb_summary_enabled is False and config.Settings.load().kb_summary_enabled is False
    from voicecue.settings_dialog import SettingsDialog
    s = config.Settings.load()
    d = SettingsDialog(s, ["螢幕A"], [])
    assert d.kb_summary.isChecked() is False and d.kb_rescan.value() == 5
    d.kb_summary.setChecked(True)
    d.kb_rescan.setValue(0)
    d.save_to(s) if hasattr(d, "save_to") else None
