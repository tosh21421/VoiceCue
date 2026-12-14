"""用本機假伺服器測「真正的 SDK／HTTP 路徑」：Claude（anthropic SDK）、本地模型、Groq。"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np
import pytest

from voicecue.brain import BrainRequest, ClaudeBrain, LocalBrain
from voicecue.stt import GroqWhisper

REPLY = '{"slide": 2, "box": [0.7, 0.05, 0.26, 0.25]}\n# 感測節點控制\n- ESP32 板子\n- LoRa 韌體\n'


def anthropic_sse(text, stop="end_turn"):
    ev = [("message_start", {"type": "message_start", "message": {
        "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-5", "content": [],
        "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 1}}}),
        ("content_block_start", {"type": "content_block_start", "index": 0,
                                 "content_block": {"type": "text", "text": ""}})]
    for i in range(0, len(text), 7):
        ev.append(("content_block_delta", {"type": "content_block_delta", "index": 0,
                                           "delta": {"type": "text_delta", "text": text[i:i + 7]}}))
    ev += [("content_block_stop", {"type": "content_block_stop", "index": 0}),
           ("message_delta", {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None},
                              "usage": {"output_tokens": 20}}),
           ("message_stop", {"type": "message_stop"})]
    return "".join(f"event: {n}\ndata: {json.dumps(d, ensure_ascii=False)}\n\n" for n, d in ev).encode()


class Fake:
    def __init__(self, handler):
        self.requests = []
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                fake.requests.append({"path": self.path, "headers": dict(self.headers), "body": body})
                handler(self, body, len(fake.requests))

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def close(self):
        self.srv.shutdown()


def send(h, code, body, ctype):
    h.send_response(code)
    h.send_header("Content-Type", ctype)
    h.send_header("Content-Length", str(len(body)))
    h.end_headers()
    h.wfile.write(body)


def run_brain(brain, req):
    ev = []
    brain.generate(req, lambda k, d: ev.append((k, d)), threading.Event())
    return ev


@pytest.fixture
def jpeg():
    from PIL import Image
    from voicecue.capture import encode_jpeg
    return encode_jpeg(Image.new("RGB", (1920, 1080), (40, 60, 90)))


def test_claude_stream_real_sdk(jpeg, make_pptx):
    import anthropic
    from voicecue.deck import load_deck
    fake = Fake(lambda h, b, n: send(h, 200, anthropic_sse(REPLY), "text/event-stream"))
    try:
        client = anthropic.Anthropic(api_key="test-key", base_url=fake.url, max_retries=0)
        brain = ClaudeBrain("test-key", client=client)
        ev = run_brain(brain, BrainRequest("右上角那塊幫我補充", "右上", 2, jpeg, load_deck(make_pptx())))
    finally:
        fake.close()
    assert ev[0] == ("header", {"slide": 2, "box": [0.7, 0.05, 0.26, 0.25]})
    assert "".join(d for k, d in ev if k == "text").startswith("# 感測節點控制")
    assert ev[-1] == ("done", None)
    r = fake.requests[0]
    body = json.loads(r["body"])
    assert r["path"].startswith("/v1/messages")
    assert body["model"] == "claude-opus-5-5" and body["stream"] is True
    assert body["thinking"] == {"type": "adaptive"} and body["output_config"] == {"effort": "low"}
    assert body["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in r["headers"].get("anthropic-beta", "")
    assert body["system"][1]["cache_control"] == {"type": "ephemeral", "ttl": "1h"}
    assert "ESP32" in body["system"][1]["text"]
    content = body["messages"][0]["content"]
    assert content[0]["type"] == "image" and content[0]["source"]["media_type"] == "image/jpeg"
    assert "右上" in content[1]["text"]


def test_claude_retries_without_fallbacks():
    def h(handler, body, n):
        if n == 1:
            err = {"type": "error", "error": {"type": "invalid_request_error", "message": "fallbacks: not enabled"}}
            send(handler, 400, json.dumps(err).encode(), "application/json")
        else:
            send(handler, 200, anthropic_sse(REPLY), "text/event-stream")
    import anthropic
    fake = Fake(h)
    try:
        brain = ClaudeBrain("k", client=anthropic.Anthropic(api_key="k", base_url=fake.url, max_retries=0))
        ev = run_brain(brain, BrainRequest("補充"))
    finally:
        fake.close()
    assert ev[-1] == ("done", None)
    assert "fallbacks" not in json.loads(fake.requests[1]["body"])


def test_claude_refusal_and_auth_error():
    import anthropic
    fake = Fake(lambda h, b, n: send(h, 200, anthropic_sse("抱歉", stop="refusal"), "text/event-stream"))
    try:
        brain = ClaudeBrain("k", client=anthropic.Anthropic(api_key="k", base_url=fake.url, max_retries=0))
        ev = run_brain(brain, BrainRequest("補充"))
    finally:
        fake.close()
    assert ev[-1][0] == "error" and "拒絕" in ev[-1][1]

    err = {"type": "error", "error": {"type": "authentication_error", "message": "bad key"}}
    fake = Fake(lambda h, b, n: send(h, 401, json.dumps(err).encode(), "application/json"))
    try:
        brain = ClaudeBrain("k", client=anthropic.Anthropic(api_key="k", base_url=fake.url, max_retries=0))
        ev = run_brain(brain, BrainRequest("補充"))
    finally:
        fake.close()
    assert ev == [("error", "Claude 金鑰無效，請到設定重新輸入。")]


def test_local_brain_openai_sse(jpeg):
    def h(handler, body, n):
        out = b""
        for i in range(0, len(REPLY), 5):
            out += b"data: " + json.dumps({"choices": [{"delta": {"content": REPLY[i:i + 5]}}]}).encode() + b"\n\n"
        out += b"data: [DONE]\n\n"
        send(handler, 200, out, "text/event-stream")
    fake = Fake(h)
    try:
        ev = run_brain(LocalBrain(fake.url + "/v1", "qwen", vision=True), BrainRequest("右上補充", "右上", None, jpeg))
    finally:
        fake.close()
    assert ev[0][0] == "header" and ev[-1] == ("done", None)
    body = json.loads(fake.requests[0]["body"])
    assert fake.requests[0]["path"] == "/v1/chat/completions" and body["model"] == "qwen"
    assert body["messages"][1]["content"][0]["type"] == "image_url"


def test_local_brain_unreachable():
    ev = run_brain(LocalBrain("http://127.0.0.1:9/v1", timeout=2), BrainRequest("x"))
    assert ev[0][0] == "error" and "連不上" in ev[0][1]


def test_groq_multipart():
    fake = Fake(lambda h, b, n: send(h, 200, json.dumps({"text": "右上角幫我補充"}).encode(), "application/json"))
    try:
        g = GroqWhisper("gsk_test", "PLC, LoRa", url=fake.url + "/openai/v1/audio/transcriptions")
        text = g.transcribe(np.zeros(16000, np.float32))
    finally:
        fake.close()
    assert text == "右上角幫我補充"
    r = fake.requests[0]
    assert r["headers"]["Authorization"] == "Bearer gsk_test"
    assert b"whisper-large-v3-turbo" in r["body"] and b"RIFF" in r["body"] and b"LoRa" in r["body"]
