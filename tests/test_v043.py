"""v0.4.3：查資料夾讀 .ipynb／.py、檔案很多時先讀文件、大檔只收前面、自動專有名詞。"""
import json
from types import SimpleNamespace

from voicecue import kb as kbmod
from voicecue.deck import Deck, ShapeInfo, SlideInfo, deck_terms
from voicecue.documents import extract_units
from voicecue.kb import KnowledgeBase, clean_query
from voicecue.stt import initial_prompt


def _nb(path, cells, v4=True):
    if v4:
        data = {"nbformat": 4, "nbformat_minor": 5, "metadata": {}, "cells": cells}
    else:
        data = {"nbformat": 3, "worksheets": [{"cells": cells}]}
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def md(text):
    return {"cell_type": "markdown", "metadata": {}, "source": text.splitlines(True)}


def code(src, out=None):
    c = {"cell_type": "code", "metadata": {}, "source": src, "outputs": [], "execution_count": 1}
    if out:
        c["outputs"] = [{"output_type": "stream", "name": "stdout", "text": out}]
    return c


def _demo_folder(tmp_path):
    root = tmp_path / "Greenhouse"
    (root / "notebooks").mkdir(parents=True)
    _nb(root / "notebooks" / "01_sensor_check.ipynb",
        [md("# 01 感測器檢查\n找取樣頻率"), code("freqs = np.linspace(1, 60, 401)", "最佳取樣頻率 7.1234 Hz")])
    _nb(root / "notebooks" / "02_soil_moisture.ipynb", [md("# 02 土壤濕度\n調整濕度計"), code("amp = fit_moisture(data)")])
    _nb(root / "notebooks" / "03_weather.ipynb", [md("# 03 ET0 T2 量測"), code("et0 = fit_weather(data)")])
    _nb(root / "notebooks" / "04_auto_irrigation.ipynb",
        [md("# 04 全區自動灌溉流程\n本筆記本是檢測流程的依據：依序執行第 1 到第 7 點灌溉"),
         code("for step in steps:\n    run(step)", "全部完成，自動 3.2 小時（手動約 36 小時）"),
         md("## Penman 節水率\n第 3 輪 68.7%，第 12 輪 98.63%")])
    (root / "README.md").write_text("Greenhouse 專案說明：量測資料放在 data 資料夾。", encoding="utf-8")
    return root


def test_ipynb_units_cells_and_outputs(tmp_path):
    p = _nb(tmp_path / "a.ipynb", [md("# 標題一\n說明文字"), code("x = 1", "印出 42"),
                                   {"cell_type": "raw", "source": ""}, md("# 標題二\n第二段")])
    units = extract_units(p)
    assert len(units) == 2                      # 新的標題開新的一段
    assert units[0].label == "第 1–2 格" and units[0].title == "標題一"
    assert "程式碼：\nx = 1" in units[0].text and "印出 42" in units[0].text
    assert units[1].label == "第 4 格" and "第二段" in units[1].text
    old = _nb(tmp_path / "b.ipynb", [{"cell_type": "code", "input": "y = 2", "outputs": []}], v4=False)
    assert "y = 2" in extract_units(old)[0].text


def test_ipynb_long_outputs_and_images_are_trimmed(tmp_path):
    big = {"output_type": "execute_result", "data": {"text/plain": "9" * 5000, "image/png": "AAAA"}}
    p = _nb(tmp_path / "c.ipynb", [{"cell_type": "code", "source": "plot()", "outputs": [big]}])
    text = extract_units(p)[0].text
    assert len(text) < 400 and "AAAA" not in text


def test_spoken_question_finds_the_right_notebook(tmp_path):
    root = _demo_folder(tmp_path)
    kb = KnowledgeBase()
    n_files, _ = kb.build([str(root)])
    assert n_files == 5 and not kb.skipped and not kb.limits
    # 使用者在 v0.4.1 實際講過、當時 0 段的三句
    q1 = clean_query("幫我從資料夾找,這些檢測的流程是不是有依據?那這個測試的流程是依據哪一個?01到04,哪一個IPYNB?")
    hits = kb.search(q1)
    assert hits and hits[0].name == "04_auto_irrigation.ipynb"
    q2 = clean_query("幫我調一下圖6、Penman節水率的這個部分。它68.7到98.63對應的輪次分別是哪幾輪?從資料夾裡面找。")
    hits = kb.search(q2)
    assert hits and hits[0].name == "04_auto_irrigation.ipynb" and "98.63" in hits[0].text
    hits = kb.search(clean_query("最佳取樣頻率是多少"))
    assert hits and hits[0].name.startswith("01_")


def test_many_files_documents_first(tmp_path, monkeypatch):
    root = _demo_folder(tmp_path)
    data = root / "aaa_data"                    # 字母排前面、數量很多的表格檔
    data.mkdir()
    for i in range(30):
        (data / f"run{i:03d}.csv").write_text("time,value\n1,2\n", encoding="utf-8")
    monkeypatch.setattr(kbmod, "MAX_FILES", 10)
    kb = KnowledgeBase()
    n_files, _ = kb.build([str(root)])
    assert n_files == 10
    names = {c.file.replace("\\", "/").rsplit("/", 1)[-1] for c in kb.chunks}
    assert {"01_sensor_check.ipynb", "04_auto_irrigation.ipynb", "README.md"} <= names
    assert kb.limits and "25 個表格或程式檔沒讀" in kb.limits[0]
    assert not kb.skipped                       # 上限不算「讀不了」


def test_huge_files_only_keep_the_front(tmp_path):
    root = tmp_path / "logs"
    root.mkdir()
    (root / "huge.txt").write_text("\n\n".join(f"第 {i} 行 量測紀錄 " + "資料" * 40 for i in range(4000)),
                                   encoding="utf-8")
    (root / "table.csv").write_text("a,b\n" + "\n".join(f"{i},{i*2}" for i in range(20000)), encoding="utf-8")
    kb = KnowledgeBase()
    kb.build([str(root)])
    by_file = {}
    for c in kb.chunks:
        by_file.setdefault(c.file.rsplit("/", 1)[-1], []).append(c)
    assert sum(len(c.text) for c in by_file["huge.txt"]) < kbmod.MAX_FILE_CHARS * 1.3
    assert sum(len(c.text) for c in by_file["table.csv"]) < kbmod.MAX_CSV_CHARS * 1.3
    assert any("2 個很長的檔只讀了前面" in x for x in kb.limits)


def test_chunk_budget_stops_cleanly(tmp_path, monkeypatch):
    root = _demo_folder(tmp_path)
    monkeypatch.setattr(kbmod, "MAX_CHUNKS", 2)
    kb = KnowledgeBase()
    n_files, n_chunks = kb.build([str(root)])
    assert n_files < 5 and any("索引已滿" in x for x in kb.limits)


def test_cache_reused_and_upgraded(tmp_path):
    root = _demo_folder(tmp_path)
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "index.json").write_text(json.dumps({"v": 1, "files": {"x": {"sig": "1:1", "units": []}}}))
    kb = KnowledgeBase(cache)
    kb.build([str(root)])
    data = json.loads((cache / "index.json").read_text(encoding="utf-8"))
    assert data["v"] == kbmod.CACHE_VERSION and "x" not in data["files"]
    kb2 = KnowledgeBase(cache)
    assert kb2.build([str(root)]) == kb.build([str(root)])


def test_python_files_are_searchable(tmp_path):
    root = tmp_path / "code"
    root.mkdir()
    (root / "calib_flow.py").write_text('"""全區自動灌溉：第 1 點到第 7 點"""\n\ndef run_all():\n    pass\n',
                                        encoding="utf-8")
    kb = KnowledgeBase()
    kb.build([str(root)])
    hits = kb.search(clean_query("自動灌溉第 1 點到第 7 點的程式在哪"))
    assert hits and hits[0].name == "calib_flow.py"


def _deck():
    s1 = SlideInfo(1, "全區自動灌溉", [ShapeInfo("t", "text", "關閉 PLC 之後統計 Penman fidelity", (0, 0, 1, 1)),
                                    ShapeInfo("t2", "text", "LoRa on ESP32, PLC off, the result", (0, 0, 1, 1))])
    s2 = SlideInfo(2, "圖6：Penman 節水率", [ShapeInfo("t", "text", "68.7% → 98.63%  Fig. 6", (0, 0, 1, 1))])
    return Deck("x.pptx", 16, 9, [s1, s2])


def test_deck_terms_pick_acronyms_and_titles():
    terms = deck_terms(_deck())
    parts = [t.strip() for t in terms.split(",")]
    assert parts[0] in ("PLC", "Penman")       # 出現最多次的排前面
    for w in ("PLC", "Penman", "LoRa", "ESP32", "全區自動灌溉", "節水率"):
        assert w in parts
    for w in ("the", "Fig", "68.7"):
        assert w not in parts
    assert deck_terms(None) == ""
    many = Deck("y.pptx", 16, 9, [SlideInfo(i, f"標題{i}", [ShapeInfo("t", "text", f"TERM{i:03d}", (0, 0, 1, 1))])
                                  for i in range(200)])
    assert len(deck_terms(many)) <= 160


def test_initial_prompt_merges_user_words_first():
    p = initial_prompt("Penman, PLC", "plc, LoRa, 節水率")
    assert "術語：Penman, PLC, LoRa, 節水率。" in p     # 你填的排前面、重複的只留一個
    long = initial_prompt("", ", ".join(f"WORD{i}" for i in range(100)))
    assert len(long) < 260
    assert "術語：" not in initial_prompt("", "")


def test_app_applies_deck_terms_and_can_turn_off():
    from voicecue.app import Controller as App
    fake = SimpleNamespace(stt=SimpleNamespace(deck_terms=""), deck=_deck(), s=SimpleNamespace(auto_hotwords=True))
    App.apply_deck_terms(fake)
    assert "Penman" in fake.stt.deck_terms
    fake.s.auto_hotwords = False
    App.apply_deck_terms(fake)
    assert fake.stt.deck_terms == ""
    App.apply_deck_terms(SimpleNamespace(stt=None, deck=_deck(), s=fake.s))   # 語音還沒載入也不會出錯
