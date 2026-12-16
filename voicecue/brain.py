"""三種「大腦」：雲端 Claude、本地模型（OpenAI 相容伺服器，例如 LM Studio、llama.cpp）、示範模式。

每個大腦都在背景執行緒裡跑，透過 on_event(kind, data) 回報：
  ("header", {"slide": int|None, "box": [x,y,w,h]|None})   第一行的位置資訊
  ("text", "一段字")                                         補充內容，邊寫邊送
  ("status", "正在上網搜尋…")                               進度（只顯示在框上，不算內容）
  ("error", "錯誤說明")
  ("done", None)
"""
from __future__ import annotations

import base64
import json
import re
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Callable

from . import prompts
from .deck import Deck

OnEvent = Callable[[str, object], None]


@dataclass
class BrainRequest:
    transcript: str
    region_label: str | None = None
    page_hint: int | None = None
    screenshot_jpeg: bytes | None = None
    deck: Deck | None = None
    sources: list = field(default_factory=list)   # 資料夾搜尋結果（kb.Hit）
    folder_map: str = ""                          # 資料夾目錄（1.1.0）：問資料夾有什麼、或關鍵字沒找到時才附
    intent: object = None                         # search_intent.SearchIntent
    kb_configured: bool = True
    prompt_override: str | None = None           # 有值時直接用這段當使用者訊息（例如先問搜尋關鍵詞）
    style: str = "bullets"                       # bullets（條列）/ spoken（口語）
    style_note: str = ""                         # 設定裡的「自訂說話方式」
    skill_name: str = ""                         # 這次套用的技能（skills/ 資料夾）
    skill_text: str = ""

    @property
    def web(self) -> bool:
        return bool(self.intent is not None and getattr(self.intent, "web", False))


class Cancelled(Exception):
    pass


# ---------------------------------------------------------------- 上網模式的緩衝
class WebBuffer:
    """上網模式：模型可能在搜尋前先講「我來查一下」。先把字存著，看到第一行 JSON（以 { 開頭的那行）才開始往畫面送；
    中途開始搜尋就把存著的丟掉。到最後都沒看到 JSON，就整段照送。"""

    _START = re.compile(r'(?:^|\n)[ \t]*\{')

    def __init__(self, splitter: "HeaderSplitter"):
        self.splitter = splitter
        self.buf = ""
        self.live = False

    def feed(self, text: str) -> None:
        if self.live:
            self.splitter.feed(text)
            return
        self.buf += text
        m = self._START.search(self.buf)
        if m:
            self.live = True
            start = self.buf.index("{", m.start())
            rest, self.buf = self.buf[start:], ""
            self.splitter.feed(rest)

    def tool_started(self) -> None:
        if not self.live:
            self.buf = ""

    def finish(self) -> None:
        if not self.live and self.buf:
            self.splitter.feed(self.buf)
        self.buf = ""
        self.live = True


# ---------------------------------------------------------------- 回覆拆解
class HeaderSplitter:
    """把串流文字拆成「第一行 JSON」和「後面的補充內容」。

    - 開頭若有 <think>...</think>（部分本地模型會吐），直接丟掉。
    - 第一個非空白字元不是 { 的話，整段都當補充內容。
    """

    def __init__(self, on_event: OnEvent):
        self.on_event = on_event
        self.buf = ""
        self.state = "think?"   # think? → header? → body
        self.header_sent = False

    def feed(self, chunk: str) -> None:
        if not chunk:
            return
        if self.state == "body":
            self.on_event("text", chunk)
            return
        self.buf += chunk
        self._process()

    def _process(self) -> None:
        if self.state == "think?":
            s = self.buf.lstrip()
            if not s:
                return
            if s.startswith("<think>") or "<think>".startswith(s):
                if "</think>" in s:
                    self.buf = s.split("</think>", 1)[1]
                    self.state = "header?"
                elif len(s) > 20000:
                    self.buf, self.state = "", "header?"
                return
            self.state = "header?"
        if self.state == "header?":
            s = self.buf.lstrip()
            if not s:
                return
            if not s.startswith("{"):
                self._emit_header(None)
                self.state = "body"
                self.buf = ""
                self.on_event("text", s)
                return
            if "\n" not in s and len(s) < 400:
                return
            line, _, rest = s.partition("\n")
            data = None
            try:
                data = json.loads(line.strip())
            except ValueError:
                m = re.search(r"\{.*\}", line)
                if m:
                    try:
                        data = json.loads(m.group(0))
                    except ValueError:
                        data = None
            self.state = "body"
            self.buf = ""
            if isinstance(data, dict):
                self._emit_header(data)
                if rest.strip():
                    self.on_event("text", rest.lstrip("\n"))
            else:
                self._emit_header(None)
                self.on_event("text", s)

    def _emit_header(self, data) -> None:
        if not self.header_sent:
            self.header_sent = True
            self.on_event("header", data or {"slide": None, "box": None})

    def finish(self) -> None:
        if self.state != "body" and self.buf.strip():
            s = self.buf.strip()
            if s.startswith("<think>"):
                s = s.split("</think>", 1)[1] if "</think>" in s else ""
            if s.startswith("{"):
                try:
                    data = json.loads(s.splitlines()[0])
                    self._emit_header(data if isinstance(data, dict) else None)
                    s = "\n".join(s.splitlines()[1:])
                except ValueError:
                    self._emit_header(None)
            else:
                self._emit_header(None)
            if s.strip():
                self.on_event("text", s)
        self._emit_header(None)
        self.buf = ""
        self.state = "body"


def _system_blocks(deck: Deck | None) -> list[dict]:
    deck_text = prompts.DECK_HEADER + deck.text_for_prompt() if deck else prompts.NO_DECK
    return [
        {"type": "text", "text": prompts.SYSTEM_RULES},
        {"type": "text", "text": deck_text, "cache_control": {"type": "ephemeral", "ttl": "1h"}},
    ]


# ---------------------------------------------------------------- Claude
class ClaudeBrain:
    BETAS = ["server-side-fallback-2026-07-01"]

    WEB_TOOL = {"type": "web_search_20260318", "name": "web_search", "max_uses": 3}
    supports_web = True

    def __init__(self, api_key: str, model: str = "claude-opus-5-5", effort: str = "low",
                 client=None, web_timeout: float = 90.0):
        self.model = model
        self.effort = effort
        self.web_timeout = web_timeout
        self.last_model = ""
        self._use_fallbacks = True
        if client is not None:
            self.client = client
        else:
            import anthropic  # 延後載入
            self.client = anthropic.Anthropic(api_key=api_key, timeout=30.0, max_retries=1)

    def _common(self, req_deck: Deck | None) -> dict:
        kw = dict(
            model=self.model,
            thinking={"type": "adaptive"},
            output_config={"effort": self.effort},
            system=_system_blocks(req_deck),
        )
        if self._use_fallbacks:
            kw["betas"] = self.BETAS
            kw["fallbacks"] = "default"
        return kw

    def prewarm(self, deck: Deck | None) -> None:
        """開講前預熱：把簡報內容先寫進快取，之後每題首字更快。"""
        kw = self._common(deck)
        self.client.beta.messages.create(
            max_tokens=0, messages=[{"role": "user", "content": "預熱"}], **kw)

    def generate(self, req: BrainRequest, on_event: OnEvent, cancel: threading.Event) -> None:
        import anthropic

        content: list[dict] = []
        if req.screenshot_jpeg:
            content.append({"type": "image", "source": {
                "type": "base64", "media_type": "image/jpeg",
                "data": base64.standard_b64encode(req.screenshot_jpeg).decode("ascii")}})
        content.append({"type": "text", "text": prompts.user_text_for(
            req, bool(req.screenshot_jpeg), web_available=True)})
        for attempt in (1, 2):
            splitter = HeaderSplitter(on_event)
            web = req.web
            buf = WebBuffer(splitter) if web else None
            kw = self._common(req.deck)
            client = self.client
            if web:
                kw["tools"] = [dict(self.WEB_TOOL)]
                if hasattr(client, "with_options"):
                    client = client.with_options(timeout=self.web_timeout)
            try:
                with client.beta.messages.stream(
                        max_tokens=6000 if web else 4000, messages=[{"role": "user", "content": content}],
                        **kw) as stream:
                    if not web:
                        for text in stream.text_stream:
                            if cancel.is_set():
                                raise Cancelled()
                            splitter.feed(text)
                    else:
                        for ev in stream:
                            if cancel.is_set():
                                raise Cancelled()
                            et = getattr(ev, "type", "")
                            if et == "content_block_start":
                                bt = getattr(getattr(ev, "content_block", None), "type", "")
                                if bt == "server_tool_use":
                                    buf.tool_started()
                                    on_event("status", "正在上網搜尋…")
                                elif bt == "web_search_tool_result":
                                    on_event("status", "找到網路資料，正在整理…")
                            elif et == "content_block_delta":
                                d = getattr(ev, "delta", None)
                                if getattr(d, "type", "") == "text_delta":
                                    buf.feed(getattr(d, "text", ""))
                        buf.finish()
                    final = stream.get_final_message()
                splitter.finish()
                used = getattr(final, "model", "") or ""
                if used:
                    self.last_model = str(used)
                    on_event("model", self.last_model)  # 備援換模型時，這裡會是實際用到的那個
                if getattr(final, "stop_reason", None) == "refusal":
                    on_event("error", "模型拒絕回答這一題，換個說法再試一次。")
                    return
                on_event("done", None)
                return
            except Cancelled:
                return
            except anthropic.BadRequestError as e:
                # 萬一帳號不支援備援參數，拿掉再試一次
                if attempt == 1 and self._use_fallbacks and "fallback" in str(e).lower():
                    self._use_fallbacks = False
                    continue
                on_event("error", f"Claude 拒收請求：{getattr(e, 'message', e)}")
                return
            except anthropic.AuthenticationError:
                on_event("error", "Claude 金鑰無效，請到設定重新輸入。")
                return
            except anthropic.PermissionDeniedError:
                on_event("error", "這把 Claude 金鑰沒有權限使用這個模型。")
                return
            except anthropic.RateLimitError:
                on_event("error", "Claude 用量達到上限，稍後再試。")
                return
            except anthropic.APIStatusError as e:
                on_event("error", f"Claude 伺服器錯誤（{e.status_code}），稍後再試。")
                return
            except anthropic.APIConnectionError:
                on_event("error", "連不上 Claude，請檢查網路（場地 Wi-Fi 或公司 proxy 可能擋住）。")
                return


# ---------------------------------------------------------------- 本地模型
class LocalBrain:
    """OpenAI 相容的 /chat/completions 串流介面：LM Studio、llama.cpp server、vLLM、Ollama 都有。"""

    def __init__(self, base_url: str, model: str = "", api_key: str = "", vision: bool = False,
                 timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.vision = vision
        self.timeout = timeout
        self.last_model = ""

    def generate(self, req: BrainRequest, on_event: OnEvent, cancel: threading.Event) -> None:
        system = "\n\n".join(b["text"] for b in _system_blocks(req.deck))
        use_img = bool(self.vision and req.screenshot_jpeg)
        text = prompts.user_text_for(req, use_img, web_available=False)
        if use_img:
            b64 = base64.standard_b64encode(req.screenshot_jpeg).decode("ascii")
            user_content: object = [
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                {"type": "text", "text": text},
            ]
        else:
            user_content = text
        body = {"messages": [{"role": "system", "content": system},
                             {"role": "user", "content": user_content}],
                "stream": True, "max_tokens": 800, "temperature": 0.3}
        if self.model:
            body["model"] = self.model
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        reqobj = urllib.request.Request(self.base_url + "/chat/completions",
                                        data=json.dumps(body).encode("utf-8"), headers=headers)
        splitter = HeaderSplitter(on_event)
        try:
            with urllib.request.urlopen(reqobj, timeout=self.timeout) as resp:
                for raw in resp:
                    if cancel.is_set():
                        return
                    line = raw.decode("utf-8", "replace").strip()
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        break
                    try:
                        obj = json.loads(payload)
                        if not self.last_model and isinstance(obj, dict) and obj.get("model"):
                            self.last_model = str(obj["model"])
                            on_event("model", self.last_model)  # 伺服器實際用的模型
                        delta = obj["choices"][0].get("delta") or {}
                    except (ValueError, KeyError, IndexError, TypeError):
                        continue
                    piece = delta.get("content") or ""
                    if piece:
                        splitter.feed(piece)
        except urllib.error.HTTPError as e:
            on_event("error", f"本地模型回錯誤（{e.code}）。請確認網址和模型名稱。")
            return
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            on_event("error", f"連不上本地模型（{self.base_url}）：{e}")
            return
        splitter.finish()
        on_event("done", None)


# ---------------------------------------------------------------- 示範
class DemoBrain:
    """不呼叫任何模型，用來測試灰框、透明度和顯示效果。"""

    TEXT = ("# 補充（示範內容）\n"
            "- 這是示範模式，沒有呼叫任何模型\n"
            "- 灰框位置來自你說的方位詞\n"
            "- 透明度可用控制條或熱鍵調整\n"
            "- 真正使用時請到設定選 Claude 或本地模型\n")
    SPOKEN = ("# 補充（示範內容）\n"
              "這是示範模式的口語風格，沒有呼叫任何模型。灰框的位置來自你說的方位詞，"
              "真正使用時請到設定選 Claude 或本地模型。\n")

    def __init__(self, delay: float = 1.2, char_delay: float = 0.02):
        self.delay = delay
        self.char_delay = char_delay

    def generate(self, req: BrainRequest, on_event: OnEvent, cancel: threading.Event) -> None:
        end = time.monotonic() + self.delay
        while time.monotonic() < end:
            if cancel.is_set():
                return
            time.sleep(0.05)
        on_event("header", {"slide": req.page_hint, "box": None})
        text = self.SPOKEN if getattr(req, "style", "bullets") == "spoken" else self.TEXT
        for line in text.splitlines(keepends=True):
            if cancel.is_set():
                return
            on_event("text", line)
            time.sleep(self.char_delay * len(line))
        on_event("done", None)
