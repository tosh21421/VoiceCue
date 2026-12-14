"""v0.7：控制條顯示目前用哪個模型（雲端哪個 Claude、本機哪個伺服器）。"""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from voicecue import config, modelinfo


def _s(**kw):
    s = config.Settings()
    for k, v in kw.items():
        setattr(s, k, v)
    return s


def test_short_claude_names():
    assert modelinfo.short_claude("claude-opus-5-5") == "Opus 5.5"
    assert modelinfo.short_claude("claude-sonnet-5") == "Sonnet 5"
    assert modelinfo.short_claude("claude-haiku-4-5-20251001") == "Haiku 4.5"
    assert modelinfo.short_claude("gpt-oss:20b") == "gpt-oss:20b"


def test_labels_for_each_brain():
    assert modelinfo.label_from_settings(_s(brain="cli")) == "雲端・Claude Code（claude -p）・Claude Code 預設（回答一次後顯示）"
    assert modelinfo.label_from_settings(_s(brain="cli"), actual="claude-opus-5-5").endswith("Opus 5.5")
    assert modelinfo.label_from_settings(_s(brain="claude", claude_model="claude-opus-5-5")) == "雲端・Claude API 金鑰・Opus 5.5"
    lab = modelinfo.label_from_settings(_s(brain="local", local_url="http://127.0.0.1:11434/v1", local_model="qwen3:8b"))
    assert lab == "本機・Ollama・qwen3:8b"
    lab = modelinfo.label_from_settings(_s(brain="local", local_url="http://192.168.1.20:8080/v1", local_model=""))
    assert lab == "區網 192.168.1.20・llama.cpp・伺服器目前載入的模型"
    lab = modelinfo.label_from_settings(_s(brain="local", local_url="http://localhost:9999/v1"), local_server="LM Studio",
                                        actual="gemma-3-12b")
    assert lab == "本機・LM Studio・gemma-3-12b"
    assert "copilot" in modelinfo.label_from_settings(_s(brain="cli_custom"))
    assert "示範" in modelinfo.label_from_settings(_s(brain="demo"))


ROUTES = {
    "ollama": {"/api/version": {"version": "0.13.1"},
               "/api/ps": {"models": [{"name": "qwen3:8b"}]},
               "/v1/models": {"data": [{"id": "qwen3:8b", "owned_by": "library"}, {"id": "llama3.2:3b", "owned_by": "library"}]}},
    "llamacpp": {"/props": {"default_generation_settings": {}, "model_path": "D:\\models\\Qwen3-8B-Q4_K_M.gguf"},
                 "/v1/models": {"data": [{"id": "Qwen3-8B-Q4_K_M.gguf", "owned_by": "llamacpp"}]}},
    "lmstudio": {"/api/v0/models": {"data": [{"id": "gemma-3-12b", "state": "loaded"}, {"id": "phi-4", "state": "not-loaded"}]},
                 "/v1/models": {"data": [{"id": "gemma-3-12b", "owned_by": "organization_owner"}]}},
}


@pytest.fixture
def server():
    started = []

    def start(kind):
        routes = ROUTES[kind]

        class H(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                body = routes.get(self.path)
                if body is None:
                    self.send_response(404); self.end_headers(); return
                data = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass
        srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        started.append(srv)
        return f"http://127.0.0.1:{srv.server_address[1]}/v1"
    yield start
    for s in started:
        s.shutdown()


def test_probe_ollama(server):
    info = modelinfo.probe_local(server("ollama"))
    assert info["server"] == "Ollama 0.13.1" and info["loaded"] == "qwen3:8b"
    assert info["models"] == ["qwen3:8b", "llama3.2:3b"] and info["reachable"]


def test_probe_llamacpp(server):
    info = modelinfo.probe_local(server("llamacpp"))
    assert info["server"] == "llama.cpp" and info["loaded"] == "Qwen3-8B-Q4_K_M.gguf"


def test_probe_lmstudio(server):
    info = modelinfo.probe_local(server("lmstudio"))
    assert info["server"] == "LM Studio" and info["loaded"] == "gemma-3-12b"
    text = modelinfo.local_detail_text(info, "")
    assert "目前載入記憶體的模型：gemma-3-12b" in text


def test_probe_unreachable_falls_back_to_port_guess():
    info = modelinfo.probe_local("http://127.0.0.1:11434/v1", timeout=0.3)
    if info["reachable"]:
        pytest.skip("這台剛好有開 Ollama")
    assert info["server"] == "Ollama（猜的）"
    assert "連不上" in modelinfo.local_detail_text(info)


def test_local_brain_reports_model(server):
    """LocalBrain 串流時把伺服器回的 model 欄位送出來。"""
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from voicecue.brain import BrainRequest, LocalBrain

    class H(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for piece in ['{"slide": null, "box": null}\n', "# 好\n內容"]:
                chunk = {"model": "qwen3:8b", "choices": [{"delta": {"content": piece}}]}
                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")

        def log_message(self, *a):
            pass
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        events = []
        LocalBrain(f"http://127.0.0.1:{srv.server_address[1]}/v1").generate(
            BrainRequest("x"), lambda k, d: events.append((k, d)), threading.Event())
    finally:
        srv.shutdown()
    assert ("model", "qwen3:8b") in events and events[-1] == ("done", None)
    assert sum(1 for k, _ in events if k == "model") == 1


def test_claude_brain_reports_actual_model():
    from types import SimpleNamespace
    from voicecue.brain import BrainRequest, ClaudeBrain

    class Stream:
        text_stream = iter(['{"slide": null, "box": null}\n', "# 好\n內容"])

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get_final_message(self):
            return SimpleNamespace(model="claude-opus-5", stop_reason="end_turn")
    client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(stream=lambda **kw: Stream())))
    events = []
    b = ClaudeBrain("k", client=client)
    b.generate(BrainRequest("x"), lambda k, d: events.append((k, d)), threading.Event())
    assert ("model", "claude-opus-5") in events and b.last_model == "claude-opus-5"
