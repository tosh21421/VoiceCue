"""v0.4：PDF／Word 讀取、指定資料夾搜尋、口述判斷要不要查資料夾或上網、上網模式、拖檔。"""
import json
import shutil
import threading
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QDropEvent

from voicecue import config
from voicecue.brain import BrainRequest, ClaudeBrain, WebBuffer, HeaderSplitter
from voicecue.kb import KnowledgeBase, clean_query, tokenize
from voicecue.search_intent import parse_search

FIX = Path(__file__).parent / "fixtures"
REPLY = '{"slide": null, "box": null}\n# 灌溉節水率\n- 資料夾：單發 97.3%（來源：report.docx）\n- 網路：業界約 99%（來源：example）\n'


def pump(qapp, cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        qapp.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


# ---------------------------------------------------------------- 讀 PDF／Word
def test_load_pdf_and_docx_as_deck():
    from voicecue.deck import load_deck
    d = load_deck(FIX / "slides.pdf")
    assert d.kind == "pdf" and len(d.slides) == 2 and d.unit == "頁"
    assert abs(d.aspect - 16 / 9) < 0.01 and d.has_layout
    assert d.slides[0].title == "溫室監測系統總覽" and d.slides[0].shapes == []
    assert "節水率 97.3%" in d.slides[1].body
    assert "第 2 頁：灌溉結果" in d.text_for_prompt()

    w = load_deck(FIX / "report.docx")
    assert w.kind == "docx" and not w.has_layout and w.unit == "段"
    titles = [s.title for s in w.slides]
    assert "1. 系統架構" in titles and "2. 灌溉節水率" in titles
    sec = w.slides[titles.index("2. 灌溉節水率")]
    assert "97.3%" in sec.body and "ET0（毫米）" in sec.body          # 表格也讀到
    assert "第 3 段" in w.text_for_prompt()


def test_load_unsupported_gives_chinese_error(tmp_path):
    from voicecue.deck import load_deck
    (tmp_path / "old.ppt").write_bytes(b"x")
    with pytest.raises(RuntimeError, match="另存成 .pptx"):
        load_deck(tmp_path / "old.ppt")
    with pytest.raises(RuntimeError, match="不支援"):
        load_deck(tmp_path / "a.key")


def test_docx_deck_box_uses_screen_ratio():
    from voicecue import planner
    from voicecue.deck import load_deck
    from voicecue.region import parse_region
    w = load_deck(FIX / "report.docx")
    p = planner.plan_pending(parse_region("右上角"), 1, w, 1920, 1080)
    assert p.rect[0] >= 1280 - 1 and p.rect[1] == 0 and not p.snapped


# ---------------------------------------------------------------- 資料夾搜尋
@pytest.fixture
def kb_folder(tmp_path, make_pptx):
    root = tmp_path / "年度報告"
    (root / "sub").mkdir(parents=True)
    shutil.copy(FIX / "report.docx", root / "report.docx")
    shutil.copy(FIX / "slides.pdf", root / "sub" / "slides.pdf")
    shutil.copy(make_pptx(), root / "deck.pptx")
    (root / "筆記.md").write_text("# 雜記\n\n夜間澆水可以把等待時間從 300 公升降到 5 公升。\n\n午餐吃牛肉麵。", encoding="utf-8")
    (root / "node_modules").mkdir()
    (root / "node_modules" / "junk.txt").write_text("夜間澆水 夜間澆水", encoding="utf-8")
    (root / "~$report.docx").write_bytes(b"lock")
    (root / "broken.pdf").write_bytes(b"not a pdf")
    return root


def test_kb_index_and_search(kb_folder, tmp_path):
    kb = KnowledgeBase(tmp_path / "cache")
    n_files, n_chunks = kb.build([str(kb_folder)])
    assert n_files == 4 and n_chunks >= 4                 # broken.pdf、暫存檔、node_modules 都跳過
    assert any("broken.pdf" in s for s in kb.skipped)
    hits = kb.search(clean_query("幫我在資料夾內搜尋夜間澆水相關內容"))
    names = [h.name for h in hits]
    assert set(names[:2]) == {"筆記.md", "report.docx"}        # 兩份都有寫到夜間澆水
    assert "5 公升" in hits[names.index("筆記.md")].text
    hits = kb.search("灌溉節水率 ET0")
    assert hits[0].name in ("report.docx", "slides.pdf") and "97.3" in hits[0].text
    assert kb.search("完全無關的香蕉蛋糕") == []
    # 快取：第二次不用重讀
    kb2 = KnowledgeBase(tmp_path / "cache")
    import voicecue.kb as kbmod
    calls = []
    orig = kbmod.extract_units
    kbmod.extract_units = lambda p: calls.append(p) or orig(p)
    try:
        kb2.build([str(kb_folder)])
    finally:
        kbmod.extract_units = orig
    assert [Path(c).name for c in calls] == ["broken.pdf"]   # 只有壞掉的又試一次
    assert len(kb2.chunks) == n_chunks


def test_kb_folder_filter(tmp_path):
    a, b = tmp_path / "甲", tmp_path / "乙"
    a.mkdir(); b.mkdir()
    (a / "x.txt").write_text("灌溉水塔溫度 10 噸", encoding="utf-8")
    (b / "y.txt").write_text("灌溉水塔維修紀錄", encoding="utf-8")
    kb = KnowledgeBase(None)
    kb.build([str(a), str(b)])
    assert {h.name for h in kb.search("灌溉水塔")} == {"x.txt", "y.txt"}
    assert [h.name for h in kb.search("灌溉水塔", folders=[str(b)])] == ["y.txt"]


def test_tokenize_and_clean_query():
    t = tokenize("ESP32 的灌溉節水率")
    assert "esp32" in t and "灌溉" in t and "節水" in t
    q = clean_query("幫我在資料夾內搜尋灌溉節水率相關內容，沒有再去網路上找", "第2頁 標題")
    assert "灌溉節水率" in q and "資料夾" not in q and "網路" not in q and "標題" in q


# ---------------------------------------------------------------- 口述判斷
@pytest.mark.parametrize("text,folder,web,order,report", [
    ("幫我在資料夾內搜尋相關內容", True, False, "folder_first", True),
    ("幫我在資料夾內搜尋相關內容 沒有再去網路上找", True, True, "folder_first", True),
    ("幫我在資料夾找，找不到再上網", True, True, "folder_first", True),
    ("先上網找，再看資料夾有沒有", True, True, "web_first", False),
    ("上網查一下這個名詞", False, True, "folder_first", False),
    ("右上角那塊幫我補充", False, False, "folder_first", False),
    ("這頁的神經網路架構幫我補充", False, False, "folder_first", False),   # 「網路」是主題，不是上網
    ("在資料夾找就好，不要上網", True, False, "folder_first", True),
])
def test_parse_search(text, folder, web, order, report):
    it = parse_search(text, [])
    assert (it.folder, it.web) == (folder, web)
    if folder and web:
        assert it.order == order
    assert it.report_folder_status == report


def test_parse_search_named_folder_and_always():
    folders = [r"D:\報告\年度報告", r"D:\資料\會議紀錄"]
    it = parse_search("在年度報告裡找灌溉節水率", folders)
    assert it.folder and it.folder_names == [folders[0]]
    it = parse_search("右上角幫我補充", folders, kb_always=True)
    assert it.folder and not it.explicit and not it.web
    assert not parse_search("右上角幫我補充", [], kb_always=True).folder


# ---------------------------------------------------------------- 給模型的提示
def test_prompt_lists_sources_and_order():
    from voicecue import prompts
    from voicecue.kb import Hit
    it = parse_search("幫我在資料夾內搜尋相關內容 沒有再去網路上找", [])
    hits = [Hit(r"D:\報告\report.docx", "第 2 節", "單發灌溉節水率達到 97.3%", 5.0)]
    t = prompts.build_user_text("灌溉節水率幫我補充", None, None, False, hits, it, web_available=True)
    assert "[1] report.docx（第 2 節）：單發灌溉節水率達到 97.3%" in t
    assert "先寫資料夾的結果" in t and "網路搜尋工具" in t and "最多 6 個" in t
    t2 = prompts.build_user_text("x", None, None, False, [], it, web_available=False)
    assert "資料夾裡沒找到相關內容" in t2 and "不能上網" in t2
    t3 = prompts.build_user_text("x", None, None, False, [], parse_search("在資料夾找", []),
                                 kb_configured=False)
    assert "還沒指定要查的資料夾" in t3
    assert "資料夾" not in prompts.build_user_text("右上角補充", "右上角", None, True)


# ---------------------------------------------------------------- 上網模式
def test_web_buffer_drops_preamble():
    ev = []
    sp = HeaderSplitter(lambda k, d: ev.append((k, d)))
    wb = WebBuffer(sp)
    wb.feed("我先上網查一下")
    wb.tool_started()
    wb.feed("好，找到了。\n{\"slide\": null, \"box\": null}\n# 標")
    wb.feed("題\n- 重點\n")
    wb.finish(); sp.finish()
    assert ev[0][0] == "header"
    assert "".join(d for k, d in ev if k == "text") == "# 標題\n- 重點\n"


def anthropic_web_sse(pre, reply):
    ev = [("message_start", {"type": "message_start", "message": {
        "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-5", "content": [],
        "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 1}}})]
    idx = 0

    def text_block(t):
        nonlocal idx
        out = [("content_block_start", {"type": "content_block_start", "index": idx,
                                        "content_block": {"type": "text", "text": ""}})]
        for i in range(0, len(t), 7):
            out.append(("content_block_delta", {"type": "content_block_delta", "index": idx,
                                                "delta": {"type": "text_delta", "text": t[i:i + 7]}}))
        out.append(("content_block_stop", {"type": "content_block_stop", "index": idx}))
        idx += 1
        return out
    ev += text_block(pre)
    ev += [("content_block_start", {"type": "content_block_start", "index": idx, "content_block": {
        "type": "server_tool_use", "id": "srvtoolu_1", "name": "web_search", "input": {}}}),
        ("content_block_delta", {"type": "content_block_delta", "index": idx, "delta": {
            "type": "input_json_delta", "partial_json": json.dumps({"query": "灌溉節水率"}, ensure_ascii=False)}}),
        ("content_block_stop", {"type": "content_block_stop", "index": idx})]
    idx += 1
    ev += [("content_block_start", {"type": "content_block_start", "index": idx, "content_block": {
        "type": "web_search_tool_result", "tool_use_id": "srvtoolu_1", "content": [
            {"type": "web_search_result", "url": "https://example.com/a", "title": "Example",
             "encrypted_content": "abc", "page_age": None}]}}),
        ("content_block_stop", {"type": "content_block_stop", "index": idx})]
    idx += 1
    ev += text_block(reply)
    ev += [("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                              "usage": {"output_tokens": 20}}),
           ("message_stop", {"type": "message_stop"})]
    return "".join(f"event: {n}\ndata: {json.dumps(d, ensure_ascii=False)}\n\n" for n, d in ev).encode()


def test_claude_brain_web_mode_with_real_sdk():
    import anthropic
    from test_network import Fake, send
    fake = Fake(lambda h, b, n: send(h, 200, anthropic_web_sse("我來搜尋一下。", REPLY), "text/event-stream"))
    try:
        client = anthropic.Anthropic(api_key="k", base_url=fake.url, max_retries=0)
        brain = ClaudeBrain("k", client=client, web_timeout=77)
        it = parse_search("幫我在資料夾內搜尋相關內容 沒有再去網路上找", [])
        req = BrainRequest("灌溉節水率幫我補充", intent=it)
        ev = []
        brain.generate(req, lambda k, d: ev.append((k, d)), threading.Event())
        body = json.loads(fake.requests[0]["body"])
        assert body["tools"] == [{"type": "web_search_20260318", "name": "web_search", "max_uses": 3}]
        assert "網路搜尋工具" in body["messages"][0]["content"][-1]["text"]
        kinds = [k for k, _ in ev]
        assert ("status", "正在上網搜尋…") in ev and kinds[-1] == "done"
        text = "".join(d for k, d in ev if k == "text")
        assert "我來搜尋" not in text and text.startswith("# 灌溉節水率")
        # 沒說要上網：不帶 tools
        fake.requests.clear()
        brain.generate(BrainRequest("右上角補充"), lambda k, d: None, threading.Event())
    finally:
        fake.close()


def test_claude_cli_web_mode(tmp_path, monkeypatch):
    from test_cli import FAKE_CLAUDE, _collect, _make_exe
    from voicecue import cli_brain
    from voicecue.cli_brain import ClaudeCliBrain
    web_claude = FAKE_CLAUDE.replace('if mode == "partial":', '''if mode == "web":
    for t in ["我先查", "一下"]:
        out({{"type": "stream_event", "event": {{"type": "content_block_delta", "index": 0,
             "delta": {{"type": "text_delta", "text": t}}}}}})
    out({{"type": "stream_event", "event": {{"type": "content_block_start", "index": 1,
         "content_block": {{"type": "tool_use", "id": "t1", "name": "WebSearch", "input": {{}}}}}}}})
    out({{"type": "user", "message": {{"role": "user", "content": [{{"type": "tool_result", "tool_use_id": "t1",
         "content": "結果"}}]}}}})
    for i in range(0, len(reply), 5):
        out({{"type": "stream_event", "event": {{"type": "content_block_delta", "index": 0,
             "delta": {{"type": "text_delta", "text": reply[i:i + 5]}}}}}})
if mode == "partial":''')
    monkeypatch.setattr(cli_brain, "WORK_DIR", tmp_path / ".cli-work")
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "call.json"))
    monkeypatch.setenv("FAKE_REPLY", REPLY)
    monkeypatch.setenv("FAKE_MODE", "web")
    exe = _make_exe(tmp_path, "claude", web_claude)
    brain = ClaudeCliBrain(str(exe), web_timeout=60)
    it = parse_search("上網查一下", [])
    ev = _collect(brain, BrainRequest("灌溉節水率上網查一下", intent=it))
    call = json.loads((tmp_path / "call.json").read_text(encoding="utf-8"))
    i = call["argv"].index("--tools")
    assert call["argv"][i + 1] == "WebSearch,WebFetch" and "--allowedTools" in call["argv"]
    text = "".join(d for k, d in ev if k == "text")
    assert "我先查" not in text and text.startswith("# 灌溉節水率") and ev[-1][0] == "done"
    assert ("status", "正在上網搜尋…") in ev and ("status", "找到網路資料，正在整理…") in ev
    # 不上網時工具仍然全關
    monkeypatch.setenv("FAKE_MODE", "partial")
    _collect(brain, BrainRequest("右上角補充"))
    call = json.loads((tmp_path / "call.json").read_text(encoding="utf-8"))
    assert call["argv"][call["argv"].index("--tools") + 1] == ""


# ---------------------------------------------------------------- 拖檔與整體流程（Qt）
def _drop(widget, paths):
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
    ev = QDropEvent(QPointF(5, 5), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
    widget.dropEvent(ev)
    return ev


def test_drop_on_controlbar_loads_deck_and_folder(qapp, tmp_path, monkeypatch, kb_folder):
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "settings.json")
    monkeypatch.setattr(config, "APP_DIR", tmp_path)
    from voicecue.app import Controller
    c = Controller(qapp)
    c.s.brain = "demo"
    _drop(c.bar, [FIX / "report.docx"])
    assert pump(qapp, lambda: c.deck is not None and c.deck.kind == "docx")
    assert config.Settings.load(tmp_path / "settings.json").pptx_path.endswith("report.docx")
    assert "report.docx" in c.bar.status.toolTip()
    _drop(c.bar, [kb_folder])
    assert pump(qapp, lambda: c.kb_ready.is_set() and len(c.kb.chunks) > 0 and "索引好了" in c.bar.status.toolTip())
    assert config.Settings.load(tmp_path / "settings.json").kb_folders == [str(kb_folder)]
    assert (tmp_path / ".kb-cache" / "index.json").exists()
    # 不能用的檔
    mime = QMimeData(); mime.setUrls([QUrl.fromLocalFile(str(tmp_path / "a.exe"))])
    assert c.bar.drop_paths(mime) == []


def test_flow_folder_search_reaches_brain(qapp, tmp_path, monkeypatch, kb_folder):
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "settings.json")
    monkeypatch.setattr(config, "APP_DIR", tmp_path)
    from voicecue.app import Controller
    from voicecue.brain import DemoBrain
    seen = {}

    class Spy(DemoBrain):
        def generate(self, req, on_event, cancel):
            seen["req"] = req
            super().generate(req, on_event, cancel)
    c = Controller(qapp)
    c.s.kb_folders = [str(kb_folder)]
    c.index_kb()
    monkeypatch.setattr(c, "make_brain", lambda quiet=False: Spy(delay=0.3))
    c.req_id += 1
    c.cur = {"t0": time.perf_counter()}
    notes = []
    orig = c.overlay.set_note
    c.overlay.set_note = lambda t: (notes.append(t), orig(t))
    c.on_transcript(c.req_id, "幫我在資料夾內搜尋夜間澆水相關內容 沒有再去網路上找")
    assert pump(qapp, lambda: "示範" in c.overlay.body)
    req = seen["req"]
    assert req.intent.folder and req.intent.web and "筆記.md" in [h.name for h in req.sources]
    assert any("資料夾找到" in n for n in notes)
    # 設定關掉上網：intent.web 變 False
    c.s.allow_web = False
    c.req_id += 1
    c.cur = {"t0": time.perf_counter()}
    c.on_transcript(c.req_id, "上網查一下夜間澆水")
    assert pump(qapp, lambda: seen["req"].transcript == "上網查一下夜間澆水")
    assert seen["req"].intent is None


def test_settings_dialog_drop_and_folders(qapp, tmp_path, monkeypatch, kb_folder):
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "settings.json")
    from voicecue.settings_dialog import SettingsDialog
    s = config.Settings.load(tmp_path / "settings.json")
    dlg = SettingsDialog(s, ["螢幕 1920×1080"], [])
    _drop(dlg.pptx, [FIX / "slides.pdf"])
    assert dlg.pptx.text().endswith("slides.pdf")
    _drop(dlg.kb_list, [kb_folder, kb_folder])
    assert dlg.kb_list.folders() == [str(kb_folder)]
    dlg.accept_paths([str(FIX / "report.docx"), str(tmp_path)])
    assert dlg.pptx.text().endswith("report.docx") and dlg.kb_list.count() == 2
    dlg.kb_always.setChecked(True)
    dlg.web_timeout.setValue(120)
    dlg._save()
    s2 = config.Settings.load(tmp_path / "settings.json")
    assert s2.pptx_path.endswith("report.docx") and s2.kb_folders == [str(kb_folder), str(tmp_path)]
    assert s2.kb_always and s2.web_timeout_seconds == 120 and s2.allow_web


# ---------------- v0.4.2：口語問句查資料夾 ----------------
def _calib_folder(tmp_path):
    root = tmp_path / "溫室專案"
    root.mkdir()
    (root / "灌溉紀錄.md").write_text(
        "# 全區灌溉工時紀錄\n手動灌溉一整輪約需 36 小時，含每一站調整參數與量測等待。\n"
        "AutoFlow 自動灌溉全區 89 輪，中位數為 3.2 小時，省下約 91% 的時間。", encoding="utf-8")
    (root / "會議.txt").write_text("灌溉節水率目前 97.3%，灌溉水塔維修預計下週完成。", encoding="utf-8")
    return root


def test_spoken_questions_find_folder_content(tmp_path):
    from voicecue.kb import KnowledgeBase, clean_query, is_weak_query, query_tokens
    root = _calib_folder(tmp_path)
    kb = KnowledgeBase(tmp_path / "cache")
    kb.build([str(root)])
    q = clean_query("幫我看一下右上角這個36小時跟3.2小時是怎麼來的 幫我在資料夾內搜尋相關內容")
    assert "3.2" in query_tokens(q) and "怎麼" not in query_tokens(q)      # 口語虛字不拿去搜尋、小數點保留
    assert [h.name for h in kb.search(q)] == ["灌溉紀錄.md"]               # v0.4 這句會找不到
    assert [h.name for h in kb.search(clean_query("AutoFlow 是怎麼算的，幫我查資料夾"))] == ["灌溉紀錄.md"]
    assert kb.search(clean_query("午餐要吃什麼 查資料夾")) == []          # 無關的問題不亂回
    assert is_weak_query(clean_query("幫我在資料夾內搜尋相關內容"))


def test_weak_query_asks_model_for_keywords(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "APP_DIR", tmp_path)
    from voicecue.app import Controller
    from voicecue.region import parse_region
    root = _calib_folder(tmp_path)
    c = Controller(qapp)
    c.s.kb_folders = [str(root)]
    c.index_kb()
    assert c.kb_ready.wait(10)
    asked = {}

    class SmartBrain:
        supports_web = True

        def generate(self, req, on_event, cancel):
            asked["prompt"] = req.prompt_override
            on_event("text", "AutoFlow 全區灌溉 3.2 小時")
            on_event("done", None)
    statuses = []
    q = c.folder_query(SmartBrain(), "幫我在資料夾內搜尋相關內容", parse_region("右上角"), None, b"jpg",
                       threading.Event(), lambda k, d: statuses.append(d))
    assert "關鍵詞" in asked["prompt"] and "右上" in asked["prompt"]
    assert "autoflow" in q.lower() and any("決定要查什麼" in s for s in statuses)
    assert [h.name for h in c.kb.search(q)] == ["灌溉紀錄.md"]
    # 本地模型這類大腦：不另外問，改用上一題的頁面文字（沒有就照原樣）
    q2 = c.folder_query(object(), "幫我在資料夾內搜尋相關內容", None, None, None, threading.Event(), lambda k, d: None)
    assert q2 == ""
    assert "沒聽出要找什麼" in c.folder_note(q2, [], True)
    assert "沒找到「36 小時」" in c.folder_note("36 小時", [], True)
