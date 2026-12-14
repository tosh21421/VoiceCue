"""用假的 claude／copilot 執行檔測「本機 CLI」大腦：參數、stdin 格式、串流解析、錯誤、取消。
真正的 Claude Code 在這個測試環境沒有登入，所以只能用假的程式模擬它的 stream-json 輸出。"""
import json
import os
import stat
import sys
import threading
import time
from pathlib import Path

import pytest

from voicecue import cli_brain
from voicecue.brain import BrainRequest
from voicecue.cli_brain import ClaudeCliBrain, CustomCliBrain, split_command

REPLY = '{"slide": 2, "box": [0.7, 0.05, 0.26, 0.25]}\n# 感測節點控制\n- ESP32 板子\n- LoRa 韌體\n'

FAKE_CLAUDE = r'''#!{py}
import json, os, sys, time
mode = os.environ.get("FAKE_MODE", "partial")
log = os.environ["FAKE_LOG"]
data = sys.stdin.buffer.read().decode("utf-8")
json.dump({{"argv": sys.argv[1:], "stdin": data, "has_api_key": "ANTHROPIC_API_KEY" in os.environ,
           "cwd": os.getcwd()}}, open(log, "w", encoding="utf-8"), ensure_ascii=False)
def out(o):
    sys.stdout.write(json.dumps(o, ensure_ascii=False) + "\n"); sys.stdout.flush()
reply = os.environ.get("FAKE_REPLY", "")
out({{"type": "system", "subtype": "init", "model": "claude-opus-5-5", "tools": []}})
if mode == "auth":
    out({{"type": "assistant", "message": {{"model": "<synthetic>", "role": "assistant",
         "content": [{{"type": "text", "text": "Not logged in · Please run /login"}}]}}}})
    out({{"type": "result", "subtype": "success", "is_error": True, "result": "Not logged in · Please run /login"}})
    sys.exit(1)
if mode == "hang":
    time.sleep(60)
if mode == "partial":
    out({{"type": "stream_event", "event": {{"type": "message_start", "message": {{"id": "m1"}}}}}})
    out({{"type": "stream_event", "event": {{"type": "content_block_delta", "index": 0,
         "delta": {{"type": "thinking_delta", "thinking": "想一下"}}}}}})
    for i in range(0, len(reply), 5):
        out({{"type": "stream_event", "event": {{"type": "content_block_delta", "index": 1,
             "delta": {{"type": "text_delta", "text": reply[i:i + 5]}}}}}})
out({{"type": "assistant", "message": {{"model": "claude-opus-5-5", "role": "assistant",
     "content": [{{"type": "thinking", "thinking": ""}}, {{"type": "text", "text": reply}}]}}}})
out({{"type": "result", "subtype": "success", "is_error": False, "result": reply}})
'''

FAKE_COPILOT = r'''#!{py}
import json, os, sys
log = os.environ["FAKE_LOG"]
stdin = sys.stdin.buffer.read().decode("utf-8")
json.dump({{"argv": sys.argv[1:], "stdin": stdin}}, open(log, "w", encoding="utf-8"), ensure_ascii=False)
sys.stdout.buffer.write(os.environ.get("FAKE_REPLY", "").encode("utf-8"))
'''


def _make_exe(tmp_path, name, body):
    p = tmp_path / name
    p.write_text(body.format(py=sys.executable), encoding="utf-8")
    p.chmod(p.stat().st_mode | stat.S_IEXEC)
    return p


@pytest.fixture
def fake_env(tmp_path, monkeypatch):
    monkeypatch.setattr(cli_brain, "WORK_DIR", tmp_path / ".cli-work")
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "call.json"))
    monkeypatch.setenv("FAKE_REPLY", REPLY)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-not-leak")
    return tmp_path


def _collect(brain, req, cancel=None):
    events = []
    brain.generate(req, lambda k, d: events.append((k, d)), cancel or threading.Event())
    brain.models_seen = [d for k, d in events if k == "model"]  # v0.7：模型名稱另外檢查
    return [(k, d) for k, d in events if k != "model"]


def _body(events):
    return "".join(d for k, d in events if k == "text")


@pytest.mark.parametrize("mode", ["partial", "assistant_only"])
def test_claude_cli_streams_and_parses(fake_env, monkeypatch, make_pptx, mode):
    from voicecue.deck import load_deck
    monkeypatch.setenv("FAKE_MODE", mode)
    exe = _make_exe(fake_env, "claude", FAKE_CLAUDE)
    brain = ClaudeCliBrain(str(exe), model="", effort="low", with_image=True)
    deck = load_deck(make_pptx())
    ev = _collect(brain, BrainRequest("右上角那塊幫我補充", "右上", 2, b"\xff\xd8fakejpeg", deck))
    assert ev[0] == ("header", {"slide": 2, "box": [0.7, 0.05, 0.26, 0.25]})
    if True:  # 兩種模式都會先送 system init
        assert brain.models_seen == ["claude-opus-5-5"] and brain.last_model == "claude-opus-5-5"
    assert _body(ev).startswith("# 感測節點控制") and "LoRa" in _body(ev)
    assert "想一下" not in _body(ev)                       # 思考內容不上螢幕
    assert _body(ev).count("ESP32") == 1                  # 不會因為 assistant 完整訊息重複一次
    assert ev[-1] == ("done", None)
    call = json.loads((fake_env / "call.json").read_text("utf-8"))
    a = call["argv"]
    assert a[0] == "-p" and "--bare" not in a
    for flag in ("--no-session-persistence", "--strict-mcp-config", "--include-partial-messages"):
        assert flag in a
    assert a[a.index("--input-format") + 1] == "stream-json"
    assert a[a.index("--output-format") + 1] == "stream-json"
    assert a[a.index("--tools") + 1] == ""                 # 不開任何工具
    assert a[a.index("--effort") + 1] == "low" and "--model" not in a
    sysfile = Path(a[a.index("--system-prompt-file") + 1])
    sys_text = sysfile.read_text("utf-8")
    assert "補充小幫手" in sys_text and "ESP32" in sys_text and "備忘稿 2" in sys_text
    assert call["has_api_key"] is False                    # 走登入，不走付費金鑰
    assert Path(call["cwd"]) == fake_env / ".cli-work"
    msg = json.loads(call["stdin"].strip())
    content = msg["message"]["content"]
    assert msg["type"] == "user" and content[0]["type"] == "image"
    assert content[0]["source"]["media_type"] == "image/jpeg"
    assert "右上角那塊幫我補充" in content[1]["text"] and "附圖" in content[1]["text"]


def test_claude_cli_without_image_and_model(fake_env, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "partial")
    exe = _make_exe(fake_env, "claude", FAKE_CLAUDE)
    brain = ClaudeCliBrain(str(exe), model="claude-opus-5-5", effort="medium", with_image=False)
    ev = _collect(brain, BrainRequest("中間那張圖", None, None, b"\xff\xd8x", None))
    assert ev[-1] == ("done", None)
    call = json.loads((fake_env / "call.json").read_text("utf-8"))
    a = call["argv"]
    assert a[a.index("--model") + 1] == "claude-opus-5-5" and a[a.index("--effort") + 1] == "medium"
    content = json.loads(call["stdin"])["message"]["content"]
    assert [c["type"] for c in content] == ["text"] and "沒有附截圖" in content[0]["text"]


def test_claude_cli_not_logged_in(fake_env, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "auth")
    exe = _make_exe(fake_env, "claude", FAKE_CLAUDE)
    ev = _collect(ClaudeCliBrain(str(exe)), BrainRequest("x"))
    assert ev == [("error", cli_brain.LOGIN_HINT)]           # 不會把英文錯誤當補充內容疊上螢幕
    err = ClaudeCliBrain(str(exe)).prewarm(None)
    assert err == cli_brain.LOGIN_HINT


def test_claude_cli_missing():
    ev = _collect(ClaudeCliBrain("definitely-not-a-real-claude-xyz"), BrainRequest("x"))
    assert ev == [("error", cli_brain.NOT_FOUND_HINT)]


def test_claude_cli_cancel_kills_process(fake_env, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "hang")
    exe = _make_exe(fake_env, "claude", FAKE_CLAUDE)
    cancel = threading.Event()
    threading.Timer(0.8, cancel.set).start()
    t = time.time()
    ev = _collect(ClaudeCliBrain(str(exe)), BrainRequest("x"), cancel)
    assert time.time() - t < 5 and ev == []                 # 取消後安靜結束，不報錯


def test_claude_cli_own_timeout(fake_env, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "hang")
    exe = _make_exe(fake_env, "claude", FAKE_CLAUDE)
    ev = _collect(ClaudeCliBrain(str(exe), timeout=1.0), BrainRequest("x"))
    assert ev and ev[-1][0] == "error" and "太久" in ev[-1][1]


def test_split_command_keeps_windows_paths():
    assert split_command(r'"C:\Program Files\gh\copilot.exe" -p {prompt_file} --x') == \
        [r"C:\Program Files\gh\copilot.exe", "-p", "{prompt_file}", "--x"]
    assert split_command('copilot -p "" -s') == ["copilot", "-p", "", "-s"]


@pytest.mark.parametrize("template,via", [("{exe} -p {prompt}", "arg"), ("{exe} --file {prompt_file}", "file"),
                                          ("{exe}", "stdin")])
def test_custom_cli_modes(fake_env, template, via):
    exe = _make_exe(fake_env, "copilot", FAKE_COPILOT)
    brain = CustomCliBrain(template.replace("{exe}", f'"{exe}"'))
    ev = _collect(brain, BrainRequest("左下那個表格", "左下", None, None, None))
    assert ev[0] == ("header", {"slide": 2, "box": [0.7, 0.05, 0.26, 0.25]})
    assert "LoRa" in _body(ev) and ev[-1] == ("done", None)
    call = json.loads((fake_env / "call.json").read_text("utf-8"))
    if via == "arg":
        assert "左下那個表格" in call["argv"][1] and call["stdin"] == ""
    elif via == "file":
        assert Path(call["argv"][1]).read_text("utf-8").count("左下那個表格") == 1 and call["stdin"] == ""
    else:
        assert "左下那個表格" in call["stdin"] and "補充小幫手" in call["stdin"]


def test_custom_cli_plain_text_without_json(fake_env, monkeypatch):
    monkeypatch.setenv("FAKE_REPLY", "這是一段沒有照格式的回答\n第二行\n")
    exe = _make_exe(fake_env, "copilot", FAKE_COPILOT)
    ev = _collect(CustomCliBrain(f'"{exe}"'), BrainRequest("x"))
    assert ev[0] == ("header", {"slide": None, "box": None})
    assert "沒有照格式" in _body(ev) and ev[-1] == ("done", None)


def test_settings_default_and_v01_migration(tmp_path, monkeypatch):
    from voicecue import config
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(config, "_session_secrets", {"claude": ""})
    assert config.Settings().brain == "cli"
    old = tmp_path / "settings.json"
    old.write_text(json.dumps({"brain": "claude", "transparency": 70}), "utf-8")   # v0.1 存的檔
    s = config.Settings.load(old)
    assert s.brain == "cli" and s.transparency == 70
    old.write_text(json.dumps({"brain": "claude", "cli_command": "claude"}), "utf-8")  # v0.2 自己選的
    assert config.Settings.load(old).brain == "claude"


def test_flow_cli_brain_end_to_end(qapp, fake_env, monkeypatch, make_pptx):
    """整條流程：預設大腦（本機 claude -p）→ 灰框 → 對齊 → 補充內容上螢幕；還有沒登入時顯示中文提示。"""
    from voicecue import config
    from voicecue.app import Controller
    from voicecue.deck import load_deck
    from test_qt import _run_request, pump
    monkeypatch.setattr(config, "DEFAULT_PATH", fake_env / "settings.json")
    monkeypatch.setattr(ClaudeCliBrain, "prewarm", lambda self, deck: None)
    monkeypatch.setenv("FAKE_MODE", "partial")
    exe = _make_exe(fake_env, "claude", FAKE_CLAUDE)
    c = Controller(qapp)
    assert c.s.brain == "cli" and c.timeout_for_brain() == 30
    c.s.cli_command = str(exe)
    c.deck = load_deck(make_pptx())
    _run_request(qapp, c, "第二頁右上角幫我補充")
    assert c.cur["plan"].snapped
    assert pump(qapp, lambda: "LoRa" in c.overlay.body and c.overlay._hide_timer.isActive())
    monkeypatch.setenv("FAKE_MODE", "auth")
    _run_request(qapp, c, "左下角補充")
    assert pump(qapp, lambda: c.overlay.mode == "error")
    assert "還沒登入" in c.overlay.message
    c.on_action("dismiss")
