"""用電腦上已經登入的命令列工具當「大腦」，不必另外申請 API 金鑰。

ClaudeCliBrain：呼叫 Claude Code 的 `claude -p`，用你 Claude Code 登入的額度。
  - 系統指示（規則＋簡報文字）寫進檔案，用 --system-prompt-file 帶進去（避開 Windows 指令長度上限）。
  - 截圖和問題用 stream-json 格式從 stdin 送進去，一次問完，不必讓模型再去讀檔。
  - 平常不開任何工具（--tools ""）；講者說要上網時只開 WebSearch、WebFetch。不載入 MCP、不存對話紀錄。
  - 會拿掉子程序環境裡的 ANTHROPIC_API_KEY，確保走的是你的登入，而不是按量付費的金鑰。

CustomCliBrain：通用模式，給 `copilot -p` 這類只吐純文字的工具。指令可自己填：
  {prompt}       換成整段提示文字（太長時 Windows 會失敗，建議改用 {prompt_file}）
  {prompt_file}  換成存好提示文字的檔案路徑
  {image_file}   換成螢幕截圖的檔案路徑（工具自己看得懂才有用）
  三個都沒寫時，提示文字從 stdin 送進去。
"""
from __future__ import annotations

import json
import locale
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

from . import prompts
from .brain import BrainRequest, HeaderSplitter, OnEvent, WebBuffer, _system_blocks
from .config import APP_DIR

WORK_DIR = APP_DIR / ".cli-work"
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW：不跳黑色視窗

LOGIN_HINT = "Claude Code 還沒登入：打開終端機執行 claude，照畫面登入一次，再回來按 F8。"
NOT_FOUND_HINT = ("找不到 claude 指令。請確認這台電腦裝了 Claude Code，"
                  "或到 ⚙ → 大腦 把「CLI 指令」改成 claude 的完整路徑。")


def _system_text(deck) -> str:
    return "\n\n".join(b["text"] for b in _system_blocks(deck))


def split_command(cmd: str) -> list[str]:
    """把指令拆成參數：空白分隔，雙引號裡的空白不拆。反斜線照原樣保留（Windows 路徑）。"""
    out, cur, quoted, has = [], [], False, False
    for ch in cmd.strip():
        if ch == '"':
            quoted = not quoted
            has = True
        elif ch.isspace() and not quoted:
            if has:
                out.append("".join(cur))
                cur, has = [], False
        else:
            cur.append(ch)
            has = True
    if has:
        out.append("".join(cur))
    return out


def resolve_executable(name: str) -> str | None:
    """找出執行檔完整路徑。從桌面捷徑開的程式，PATH 可能少了 npm 或 ~/.local/bin，所以多找幾個常見位置。"""
    name = (name or "").strip().strip('"')
    if not name:
        return None
    p = Path(name)
    if p.is_file():
        return str(p)
    found = shutil.which(name)
    if found:
        return found
    if sys.platform == "win32" and not p.suffix and len(p.parts) == 1:
        home = Path(os.environ.get("USERPROFILE", str(Path.home())))
        appdata = Path(os.environ.get("APPDATA", str(home / "AppData" / "Roaming")))
        local = Path(os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local")))
        for cand in (home / ".local" / "bin" / f"{name}.exe",
                     appdata / "npm" / f"{name}.cmd",
                     local / "Programs" / name / f"{name}.exe",
                     local / "Microsoft" / "WinGet" / "Links" / f"{name}.exe"):
            if cand.is_file():
                return str(cand)
    return None


def _decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode(locale.getpreferredencoding(False) or "utf-8", "replace")


def _child_env(drop_api_keys: bool) -> dict:
    env = dict(os.environ)
    if drop_api_keys:
        for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
            env.pop(k, None)
    env.setdefault("DISABLE_AUTOUPDATER", "1")                    # 不在簡報中途自動更新
    env.setdefault("CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", "1")  # 不送使用統計，啟動也快一點
    return env


class _Proc:
    """開子程序、背景寫 stdin、逐行讀 stdout；cancel 被設起來就砍掉。"""

    def __init__(self, argv: list[str], stdin_bytes: bytes, cancel: threading.Event, env: dict,
                 timeout: float):
        WORK_DIR.mkdir(parents=True, exist_ok=True)
        self.p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, cwd=str(WORK_DIR), env=env,
                                  creationflags=_NO_WINDOW)
        self.stderr = b""
        self.killed = False
        self._cancel = cancel
        self._timeout = timeout
        threading.Thread(target=self._write, args=(stdin_bytes,), daemon=True).start()
        self._err_thread = threading.Thread(target=self._read_err, daemon=True)
        self._err_thread.start()
        threading.Thread(target=self._watch, daemon=True).start()

    def _write(self, data: bytes):
        try:
            self.p.stdin.write(data)
            self.p.stdin.close()
        except OSError:
            pass

    def _read_err(self):
        try:
            self.stderr = self.p.stderr.read() or b""
        except OSError:
            pass

    def _watch(self):
        # 使用者取消、逾時、或保險絲燒斷時把子程序砍掉
        import time
        deadline = time.monotonic() + self._timeout
        while self.p.poll() is None:
            if self._cancel.wait(0.2) or time.monotonic() > deadline:
                if self.p.poll() is None:
                    self.killed = True
                    try:
                        self.p.kill()
                    except OSError:
                        pass
                return

    def lines(self):
        for raw in self.p.stdout:
            yield raw

    def wait(self) -> int:
        try:
            code = self.p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.p.kill()
            code = -9
        self._err_thread.join(timeout=2)
        return code

    def err_tail(self, n: int = 300) -> str:
        return _decode(self.stderr).strip()[-n:]


def _looks_like_login_problem(text: str) -> bool:
    t = (text or "").lower()
    return any(k in t for k in ("not signed in", "isn't signed in", "not logged in", "please run /login",
                                "authentication", "invalid api key", "oauth", "/login"))


# ---------------------------------------------------------------- claude -p
class ClaudeCliBrain:
    supports_web = True
    WEB_TOOLS = "WebSearch,WebFetch"

    def __init__(self, command: str = "claude", model: str = "", effort: str = "low",
                 with_image: bool = True, timeout: float = 120.0, web_timeout: float = 90.0):
        self.last_model = ""
        self.command = command or "claude"
        self.model = model
        self.effort = effort
        self.with_image = with_image
        self.timeout = timeout
        self.web_timeout = web_timeout

    def build_argv(self, exe: str, system_file: Path, web: bool = False) -> list[str]:
        tools = ["--tools", self.WEB_TOOLS, "--allowedTools", "WebSearch", "WebFetch"] if web else ["--tools", ""]
        argv = [exe, "-p", "--input-format", "stream-json", "--output-format", "stream-json",
                "--verbose", "--include-partial-messages", "--no-session-persistence",
                "--strict-mcp-config", *tools, "--system-prompt-file", str(system_file)]
        if self.effort:
            argv += ["--effort", self.effort]
        if self.model:
            argv += ["--model", self.model]
        return argv

    @staticmethod
    def build_stdin(req: BrainRequest, with_image: bool) -> bytes:
        use_img = bool(with_image and req.screenshot_jpeg)
        content: list[dict] = []
        if use_img:
            import base64
            content.append({"type": "image", "source": {
                "type": "base64", "media_type": "image/jpeg",
                "data": base64.standard_b64encode(req.screenshot_jpeg).decode("ascii")}})
        content.append({"type": "text", "text": prompts.user_text_for(req, use_img, web_available=True)})
        msg = {"type": "user", "message": {"role": "user", "content": content}}
        return (json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8")

    def _write_system(self, deck) -> Path:
        WORK_DIR.mkdir(parents=True, exist_ok=True)
        path = WORK_DIR / "system.txt"
        text = _system_text(deck)
        try:
            if path.read_text(encoding="utf-8") == text:
                return path
        except OSError:
            pass
        path.write_text(text, encoding="utf-8")
        return path

    def prewarm(self, deck) -> str | None:
        """開講前先跑一次很短的問答：讓 CLI 和快取都熱起來，也順便確認有沒有登入。回傳錯誤訊息或 None。"""
        result: dict = {}

        def on_event(kind, data):
            if kind == "error":
                result["error"] = data
        req = BrainRequest("（預熱測試，只回一行 {\"slide\": null, \"box\": null} 和「# 好」）", deck=deck)
        self.generate(req, on_event, threading.Event())
        return result.get("error")

    def generate(self, req: BrainRequest, on_event: OnEvent, cancel: threading.Event) -> None:
        exe = resolve_executable(self.command)
        if not exe:
            on_event("error", NOT_FOUND_HINT)
            return
        try:
            web = req.web
            argv = self.build_argv(exe, self._write_system(req.deck), web=web)
            proc = _Proc(argv, self.build_stdin(req, self.with_image), cancel,
                         _child_env(drop_api_keys=True), max(self.timeout, self.web_timeout) if web else self.timeout)
        except OSError as e:
            on_event("error", f"沒辦法執行 claude：{e}")
            return
        splitter = HeaderSplitter(on_event)
        sink = WebBuffer(splitter) if web else splitter
        saw_delta = False
        result = None
        fallback_text: list[str] = []
        for raw in proc.lines():
            if cancel.is_set():
                break
            line = _decode(raw).strip()
            if not line.startswith("{"):
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            t = d.get("type")
            if t == "system" and d.get("model"):
                self.last_model = str(d["model"])
                on_event("model", self.last_model)
            elif t == "stream_event":
                ev = d.get("event") or {}
                delta = ev.get("delta") or {}
                if ev.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
                    saw_delta = True
                    sink.feed(delta.get("text", ""))
                elif web and ev.get("type") == "content_block_start" and \
                        (ev.get("content_block") or {}).get("type") in ("tool_use", "server_tool_use"):
                    sink.tool_started()
                    on_event("status", "正在上網搜尋…")
            elif t == "user" and web:
                on_event("status", "找到網路資料，正在整理…")
            elif t == "assistant":
                msg = d.get("message") or {}
                if msg.get("model") == "<synthetic>":
                    continue  # CLI 自己產生的錯誤訊息，等 result 再處理
                for block in msg.get("content") or []:
                    if isinstance(block, dict) and block.get("type") == "text":
                        fallback_text.append(block.get("text", ""))
            elif t == "result":
                result = d
        code = proc.wait()
        if cancel.is_set():
            return
        if proc.killed:
            on_event("error", "claude 回太久，已經停掉。")
            return
        if result is not None and (result.get("is_error") or result.get("subtype") not in (None, "success")):
            text = str(result.get("result") or "")
            if _looks_like_login_problem(text):
                on_event("error", LOGIN_HINT)
            else:
                on_event("error", "claude 回報錯誤：" + (text[:200] or str(result.get("subtype"))))
            return
        if not saw_delta and fallback_text:
            sink.feed(fallback_text[-1] if web else "".join(fallback_text))
        if web:
            sink.finish()
        if result is None and not saw_delta and not fallback_text:
            tail = proc.err_tail()
            if _looks_like_login_problem(tail):
                on_event("error", LOGIN_HINT)
            else:
                on_event("error", f"claude 沒有回任何東西（結束碼 {code}）。{tail}")
            return
        splitter.finish()
        on_event("done", None)


# ---------------------------------------------------------------- 其他 CLI（純文字）
class CustomCliBrain:
    """通用：執行一行自己填的指令，把它印出來的文字當補充內容。沒有實測過任何特定工具。"""

    PROMPT_LIMIT = 24000  # Windows 指令總長上限約 32000 字

    def __init__(self, command: str, timeout: float = 120.0):
        self.command = command
        self.timeout = timeout

    def generate(self, req: BrainRequest, on_event: OnEvent, cancel: threading.Event) -> None:
        parts = split_command(self.command)
        if not parts:
            on_event("error", "還沒填「其他 CLI」的指令：按 ⚙ → 大腦。")
            return
        exe = resolve_executable(parts[0])
        if not exe:
            on_event("error", f"找不到指令：{parts[0]}")
            return
        WORK_DIR.mkdir(parents=True, exist_ok=True)
        has_image = bool(req.screenshot_jpeg) and "{image_file}" in self.command
        prompt = (_system_text(req.deck) + "\n\n" + prompts.user_text_for(req, has_image, web_available=False))
        if has_image:
            prompt += f"\n截圖檔：{WORK_DIR / 'shot.jpg'}"
        prompt_file = WORK_DIR / "prompt.txt"
        prompt_file.write_text(prompt, encoding="utf-8")
        if has_image:
            (WORK_DIR / "shot.jpg").write_bytes(req.screenshot_jpeg)
        uses_placeholder = any(k in self.command for k in ("{prompt}", "{prompt_file}", "{image_file}"))
        if "{prompt}" in self.command and len(prompt) > self.PROMPT_LIMIT:
            on_event("error", "提示文字太長，Windows 指令放不下。請把指令裡的 {prompt} 改成 {prompt_file}。")
            return
        argv = [exe] + [a.replace("{prompt_file}", str(prompt_file))
                        .replace("{image_file}", str(WORK_DIR / "shot.jpg"))
                        .replace("{prompt}", prompt) for a in parts[1:]]
        stdin = b"" if uses_placeholder else prompt.encode("utf-8")
        try:
            proc = _Proc(argv, stdin, cancel, _child_env(drop_api_keys=False), self.timeout)
        except OSError as e:
            on_event("error", f"沒辦法執行指令：{e}")
            return
        splitter = HeaderSplitter(on_event)
        got = False
        for raw in proc.lines():
            if cancel.is_set():
                break
            text = _decode(raw)
            if text.strip():
                got = True
            splitter.feed(text.replace("\r\n", "\n"))
        code = proc.wait()
        if cancel.is_set():
            return
        if proc.killed:
            on_event("error", "指令回太久，已經停掉。")
            return
        if not got:
            on_event("error", f"指令沒有輸出任何文字（結束碼 {code}）。{proc.err_tail()}")
            return
        splitter.finish()
        on_event("done", None)
