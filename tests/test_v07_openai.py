"""OpenAI 選項：標籤、清單讀取、設定頁儲存。"""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import pytest

from voicecue import config, modelinfo


def _serve(handler):
    srv = HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_port}/v1"


def test_label_openai():
    s = SimpleNamespace(brain="openai", openai_url="https://api.openai.com/v1", openai_model="model-x")
    assert modelinfo.label_from_settings(s) == "雲端・OpenAI・model-x"
    s.openai_url = "https://example.ai/v1"
    assert modelinfo.label_from_settings(s, actual="m2") == "雲端・example.ai・m2"
    s.openai_model = ""
    assert "未設定模型" in modelinfo.label_from_settings(s)


def test_list_models_filters_and_auth():
    seen = {}

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            seen["auth"] = self.headers.get("Authorization")
            seen["path"] = self.path
            body = json.dumps({"data": [{"id": "chat-a"}, {"id": "text-embedding-3"}, {"id": "whisper-1"},
                                        {"id": "chat-b"}]}).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    srv, url = _serve(H)
    try:
        assert modelinfo.list_openai_models(url, "sk-test") == ["chat-b", "chat-a"]
        assert seen == {"auth": "Bearer sk-test", "path": "/v1/models"}
    finally:
        srv.shutdown()


def test_list_models_bad_key():
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(401); self.end_headers()

        def log_message(self, *a):
            pass
    srv, url = _serve(H)
    try:
        with pytest.raises(RuntimeError, match="金鑰不對"):
            modelinfo.list_openai_models(url, "bad")
    finally:
        srv.shutdown()


def test_settings_defaults():
    s = config.Settings()
    assert s.openai_url == "https://api.openai.com/v1" and s.openai_model == "" and s.brain == "cli"


def test_settings_dialog_openai_roundtrip(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "settings.json")
    saved = {}
    monkeypatch.setattr(config, "set_secret", lambda n, v: bool(saved.setdefault(n, v)) or True)
    monkeypatch.setattr(config, "get_secret", lambda n: "")
    from voicecue import settings_dialog
    monkeypatch.setattr(settings_dialog, "list_openai_models", lambda url, key: ["chat-b", "chat-a"])
    s = config.Settings.load()
    d = settings_dialog.SettingsDialog(s, ["螢幕A"], [], skills_dir=tmp_path / "skills")
    d.brain.setCurrentIndex(d.brain.findData("openai"))
    assert d.brain_pages.currentIndex() == d._brain_index["openai"]
    d._load_openai_models()
    assert "先貼上金鑰" in d.openai_status.text()
    d.openai_key.setText("sk-test")
    d._load_openai_models()
    assert d.openai_model.count() == 2 and "2 個" in d.openai_status.text()
    d.openai_model.setCurrentText("chat-a")
    d._save()
    s2 = config.Settings.load()
    assert (s2.brain, s2.openai_model, s2.openai_url) == ("openai", "chat-a", "https://api.openai.com/v1")
    assert saved.get("openai") == "sk-test"
    assert modelinfo.label_from_settings(s2) == "雲端・OpenAI・chat-a"
