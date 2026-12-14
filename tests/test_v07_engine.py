"""v0.7 computer-use：列計畫、API 迴圈、MCP 伺服器、claude -p 串接（全部用假的 Claude、假的滑鼠鍵盤）。"""
import io
import json
import stat
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from voicecue import cli_brain, computer_use as cu, cu_cli, cu_engine
from voicecue.cu_engine import CuSession, Plan, execute_api, is_action_request, parse_plan
from voicecue.cu_excel import ExcelController, FakeExcelApp
from voicecue.cu_mcp import CuMcpServer, build_from_config

ROWS = [["品項", "數量"], ["蘋果", 30], ["香蕉", 120], ["芭樂", 75]]


def test_action_words():
    assert is_action_request("我不會處理這些數字 幫我調整一下 我要排序跟做圖")
    assert is_action_request("你接手幫我弄")
    assert is_action_request("Computer Use 幫我把這欄排好")
    assert not is_action_request("右上角那塊幫我補充一下")
    assert not is_action_request("這張圖在講什麼")


def test_parse_plan_forms():
    p = parse_plan('```json\n{"summary": "排序並畫圖", "steps": ["讀資料", "排序", "畫長條圖"], "warnings": ["會動到 A:B"]}\n```', "幫我排")
    assert p.can_do and p.steps == ["讀資料", "排序", "畫長條圖"] and p.warnings == ["會動到 A:B"]
    assert p.as_text().startswith("1. 讀資料")
    p = parse_plan('{"summary": "要寄信，不能做", "steps": [], "can_do": false}')
    assert not p.can_do
    p = parse_plan("我看不到畫面")
    assert not p.can_do and "看不到" in p.summary


# ---------------------------------------------------------------- API 迴圈（假的 client）
def _blk(**kw):
    return SimpleNamespace(**kw)


class FakeMessages:
    def __init__(self, turns, on_call=None):
        self.turns = list(turns)
        self.calls = []
        self.on_call = on_call

    def create(self, **kw):
        self.calls.append(json.loads(json.dumps(kw, default=str)))
        if self.on_call:
            self.on_call(len(self.calls))
        content, stop = self.turns.pop(0)
        return SimpleNamespace(content=content, stop_reason=stop, model="claude-opus-5-5")


def _session(tmp_path, excel=True, **guard):
    ex = cu.ActionExecutor(cu.ScreenRect(0, 0, 1568, 882), cu.StopGuard(**guard), capturer=cu.FakeCapturer(),
                           inp=cu.FakeInput(), settle=0, sleep=lambda s: None)
    events = []
    xl = ExcelController(tmp_path / "bk", app=FakeExcelApp(ROWS)) if excel else None
    return CuSession(ex, lambda k, d: events.append((k, d)), excel=xl), events


def test_execute_api_full_loop(tmp_path):
    turns = [
        ([_blk(type="thinking", thinking="", signature="sig"),
          _blk(type="tool_use", id="t1", name="report_progress", input={"step": 1, "total": 2, "text": "讀資料"}),
          _blk(type="tool_use", id="t2", name="screenshot", input={}, toolset_name="computer")], "tool_use"),
        ([_blk(type="tool_use", id="t3", name="excel_sort", input={"range": "A1:B4", "key": "B", "ascending": False}),
          _blk(type="tool_use", id="t4", name="left_click", input={"coordinate": [10, 10]}, toolset_name="computer")],
         "tool_use"),
        ([_blk(type="text", text="已把數量由大到小排好。")], "end_turn"),
    ]
    msgs = FakeMessages(turns)
    session, events = _session(tmp_path)
    plan = Plan(summary="排序", steps=["讀資料", "排序"], request="幫我排序")
    execute_api(SimpleNamespace(messages=msgs), "claude-opus-5-5", plan, session)
    assert events[-1] == ("done", "已把數量由大到小排好。")
    assert ("progress", (1, 2, "讀資料")) in events and ("model", "claude-opus-5-5") in events
    first = msgs.calls[0]
    assert first["tools"][0] == {"type": "computer_toolset_20260801"}
    assert {t["name"] for t in first["tools"][1:]} >= {"report_progress", "excel_sort", "excel_add_chart"}
    assert "幫我排序" in first["messages"][0]["content"] and "1. 讀資料" in first["messages"][0]["content"]
    # 第二次呼叫：thinking 原樣送回，工具結果帶對 toolset_name
    second = msgs.calls[1]["messages"]
    assert second[1]["content"][0] == {"type": "thinking", "thinking": "", "signature": "sig"}
    res = second[2]["content"]
    assert "toolset_name" not in res[0] and res[0]["content"][0]["text"] == "OK"
    assert res[1]["toolset_name"] == "computer" and res[1]["content"][0]["type"] == "image"
    third = msgs.calls[2]["messages"][4]["content"]
    assert "已依 B 欄由大到小" in third[0]["content"][0]["text"] and third[1]["toolset_name"] == "computer"
    assert session.excel.backup_path is not None


def test_execute_api_stop_before_actions(tmp_path):
    session, events = _session(tmp_path)
    turns = [([_blk(type="tool_use", id="t1", name="left_click", input={"coordinate": [5, 5]}, toolset_name="computer")],
              "tool_use")]
    msgs = FakeMessages(turns, on_call=lambda n: session.guard.request())  # 模型在想的時候使用者按了停止
    execute_api(SimpleNamespace(messages=msgs), "m", Plan(steps=["x"], request="r"), session)
    assert events[-1] == ("stopped", "你按了停止")
    assert session.executor.inp.log == []


def test_execute_api_batch_error_marks_rest(tmp_path):
    session, events = _session(tmp_path, excel=False)
    turns = [([_blk(type="tool_use", id="a", name="key", input={"text": "nosuch"}, toolset_name="computer"),
               _blk(type="tool_use", id="b", name="type", input={"text": "x"}, toolset_name="computer")], "tool_use"),
             ([_blk(type="text", text="好了")], "end_turn")]
    msgs = FakeMessages(turns)
    execute_api(SimpleNamespace(messages=msgs), "m", Plan(steps=["x"], request="r"), session)
    res = msgs.calls[1]["messages"][2]["content"]
    assert res[0]["is_error"] and res[1]["content"] == cu.HALT_TEXT and res[1]["toolset_name"] == "computer"


def test_execute_api_step_limit(tmp_path):
    session, events = _session(tmp_path, excel=False, max_steps=1)
    turns = [([_blk(type="tool_use", id="a", name="screenshot", input={}, toolset_name="computer"),
               _blk(type="tool_use", id="b", name="screenshot", input={}, toolset_name="computer")], "tool_use")]
    execute_api(SimpleNamespace(messages=FakeMessages(turns)), "m", Plan(steps=["x"], request="r"), session)
    assert events[-1][0] == "stopped" and "上限" in events[-1][1]


# ---------------------------------------------------------------- MCP 伺服器
def _server(tmp_path, excel=True, **extra):
    cfg = {"screen": [0, 0, 1920, 1080], "long_edge": 1280, "max_steps": 30, "max_minutes": 10,
           "stop_file": str(tmp_path / "STOP"), "excel": excel, "backup_dir": str(tmp_path / "bk"), **extra}
    return build_from_config(cfg, capturer=cu.FakeCapturer(), inp=cu.FakeInput(),
                             excel_app=FakeExcelApp(ROWS) if excel else None)


def test_mcp_handshake_and_tools(tmp_path):
    srv = _server(tmp_path)
    r = srv.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                    "params": {"protocolVersion": "2025-06-18", "capabilities": {}}})
    assert r["result"]["protocolVersion"] == "2025-06-18" and "tools" in r["result"]["capabilities"]
    assert srv.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    tools = srv.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
    names = [t["name"] for t in tools]
    assert len(names) == 17 + 1 + 6 and "excel_add_chart" in names and "report_progress" in names
    assert "1280x720" in tools[0]["description"]
    assert len(_server(tmp_path, excel=False).tools()) == 18


def test_mcp_calls_and_stop_file(tmp_path):
    srv = _server(tmp_path)
    r = srv.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "screenshot", "arguments": {}}})
    img = r["result"]["content"][0]
    assert img["type"] == "image" and img["mimeType"] == "image/jpeg" and img["data"]
    r = srv.handle({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                    "params": {"name": "left_click", "arguments": {"coordinate": [640, 360]}}})
    assert r["result"]["content"][0]["text"] == "OK"
    assert ("move", 960, 540) in srv.executor.inp.log  # 1280 寬的截圖 → 1920 寬的螢幕
    r = srv.handle({"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                    "params": {"name": "excel_info", "arguments": {}}})
    assert "香蕉" in r["result"]["content"][0]["text"]
    (tmp_path / "STOP").write_text("stop")
    r = srv.handle({"jsonrpc": "2.0", "id": 6, "method": "tools/call",
                    "params": {"name": "left_click", "arguments": {"coordinate": [1, 1]}}})
    assert r["result"]["isError"] and "已停止" in r["result"]["content"][0]["text"]
    assert (tmp_path / "STOPPED_REASON").read_text(encoding="utf-8") == "你按了停止"


def test_mcp_serve_stream(tmp_path):
    srv = _server(tmp_path, excel=False)
    inp = io.BytesIO(b"\n".join(json.dumps(m).encode() for m in [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "ping"},
        {"jsonrpc": "2.0", "id": 3, "method": "resources/list"},
    ]) + b"\nnot json\n")
    out = io.BytesIO()
    srv.serve(inp, out)
    lines = [json.loads(x) for x in out.getvalue().decode().splitlines()]
    assert [x["id"] for x in lines] == [1, 2, 3] and lines[2]["error"]["code"] == -32601


# ---------------------------------------------------------------- claude -p（假的 claude，真的啟動 MCP 伺服器）
FAKE_CU_CLAUDE = r'''#!{py}
import json, os, subprocess, sys
argv = sys.argv[1:]
log = os.environ["FAKE_LOG"]
stdin = sys.stdin.buffer.read().decode("utf-8")
def out(o):
    sys.stdout.write(json.dumps(o, ensure_ascii=False) + "\n"); sys.stdout.flush()
json.dump({{"argv": argv, "stdin": stdin}}, open(log, "w", encoding="utf-8"), ensure_ascii=False)
if "--mcp-config" not in argv:   # 列計畫
    out({{"type": "system", "subtype": "init", "model": "claude-opus-5-5"}})
    plan = {{"summary": "依數量排序並畫長條圖", "steps": ["讀資料", "排序", "畫圖"], "warnings": []}}
    out({{"type": "result", "subtype": "success", "is_error": False, "result": json.dumps(plan, ensure_ascii=False)}})
    sys.exit(0)
cfg = json.load(open(argv[argv.index("--mcp-config") + 1], encoding="utf-8"))["mcpServers"]["voicecue_cu"]
env = dict(os.environ, **cfg["env"])
p = subprocess.Popen([cfg["command"]] + cfg["args"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env)
def rpc(i, method, params=None):
    p.stdin.write((json.dumps({{"jsonrpc": "2.0", "id": i, "method": method, "params": params or {{}}}}) + "\n").encode())
    p.stdin.flush()
    return json.loads(p.stdout.readline())
rpc(1, "initialize", {{"protocolVersion": "2025-06-18"}})
tools = [t["name"] for t in rpc(2, "tools/list")["result"]["tools"]]
out({{"type": "system", "subtype": "init", "model": "claude-opus-5-5",
     "mcp_servers": [{{"name": "voicecue_cu", "status": "connected"}}]}})
results = []
calls = [("report_progress", {{"step": 1, "total": 2, "text": "讀資料"}}), ("screenshot", {{}}),
         ("left_click", {{"coordinate": [100, 100]}}), ("report_progress", {{"step": 2, "total": 2, "text": "排序"}}),
         ("key", {{"text": "ctrl+a"}})]
if os.environ.get("FAKE_MANY"):
    calls = [("screenshot", {{}})] * 5
for i, (name, args) in enumerate(calls):
    out({{"type": "assistant", "message": {{"model": "claude-opus-5-5", "role": "assistant", "content": [
        {{"type": "tool_use", "id": "t%d" % i, "name": "mcp__voicecue_cu__" + name, "input": args}}]}}}})
    r = rpc(10 + i, "tools/call", {{"name": name, "arguments": args}})["result"]
    results.append({{"name": name, "type": r["content"][0]["type"], "isError": r.get("isError", False)}})
p.stdin.close(); p.wait(timeout=10)
json.dump({{"argv": argv, "stdin": stdin, "tools": tools, "results": results}}, open(log, "w", encoding="utf-8"),
          ensure_ascii=False)
out({{"type": "result", "subtype": "success", "is_error": False, "result": "完成：已排序。"}})
'''


@pytest.fixture
def fake_claude(tmp_path, monkeypatch):
    monkeypatch.setattr(cli_brain, "WORK_DIR", tmp_path / ".cli-work")
    monkeypatch.setattr(cu_cli, "WORK_DIR", tmp_path / ".cli-work")
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "call.json"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-not-leak")
    exe = tmp_path / "claude"
    exe.write_text(FAKE_CU_CLAUDE.format(py=sys.executable), encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    return exe


def test_plan_cli(fake_claude, tmp_path):
    plan, used, err = cu_cli.plan_cli(str(fake_claude), "", "幫我排序做圖", "AAAA", "image/png", "品項\t數量")
    assert err == "" and used == "claude-opus-5-5"
    assert plan.can_do and plan.steps == ["讀資料", "排序", "畫圖"]
    call = json.loads((tmp_path / "call.json").read_text(encoding="utf-8"))
    argv = call["argv"]
    assert argv[argv.index("--tools") + 1] == "" and "--mcp-config" not in argv
    assert "幫我排序做圖" in call["stdin"] and "品項" in call["stdin"]


def test_execute_cli_with_real_mcp_server(fake_claude, tmp_path):
    events = []
    plan = Plan(summary="s", steps=["讀資料", "排序"], request="幫我排序")
    cfg = {"screen": [0, 0, 1920, 1080], "max_steps": 30, "max_minutes": 2, "excel": False,
           "backup_dir": str(tmp_path / "bk"), "test_fakes": True}
    cu_cli.execute_cli(str(fake_claude), "", plan, cfg, lambda k, d: events.append((k, d)), threading.Event(),
                       run_dir=tmp_path / "run")
    assert events[-1] == ("done", "完成：已排序。"), events
    assert ("progress", (1, 2, "讀資料")) in events and ("progress", (2, 2, "排序")) in events
    assert [d for k, d in events if k == "action"] == [(1, "screenshot"), (2, "left_click"), (3, "key")]
    call = json.loads((tmp_path / "call.json").read_text(encoding="utf-8"))
    argv = call["argv"]
    assert argv[argv.index("--allowedTools") + 1] == "mcp__voicecue_cu" and argv[argv.index("--tools") + 1] == ""
    assert "--strict-mcp-config" in argv and "--no-session-persistence" in argv
    assert len(call["tools"]) == 18
    assert [r["type"] for r in call["results"]] == ["text", "image", "text", "text", "text"]
    assert not any(r["isError"] for r in call["results"])


def test_execute_cli_step_limit_reported(fake_claude, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_MANY", "1")
    events = []
    cfg = {"screen": [0, 0, 1920, 1080], "max_steps": 2, "max_minutes": 2, "excel": False, "test_fakes": True}
    cu_cli.execute_cli(str(fake_claude), "", Plan(steps=["x"], request="r"), cfg,
                       lambda k, d: events.append((k, d)), threading.Event(), run_dir=tmp_path / "run")
    assert events[-1][0] == "stopped" and "上限" in events[-1][1]
    call = json.loads((tmp_path / "call.json").read_text(encoding="utf-8"))
    assert [r["isError"] for r in call["results"]] == [False, False, True, True, True]


def test_execute_cli_missing(tmp_path):
    events = []
    cu_cli.execute_cli("definitely-not-claude-xyz", "", Plan(steps=["x"]), {"screen": [0, 0, 10, 10]},
                       lambda k, d: events.append((k, d)), threading.Event(), run_dir=tmp_path)
    assert events[-1][0] == "error" and "claude" in events[-1][1]
