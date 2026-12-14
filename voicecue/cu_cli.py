"""computer-use 模式走 Claude Code（claude -p）：用你 Claude Code 的登入額度，不需要 API 金鑰。

列計畫：跟平常補充一樣叫 claude -p（不開工具），只回 JSON。
動手：claude -p 加上 --mcp-config，掛上我們自己的 MCP 小伺服器（cu_mcp.py），
      只允許用那個伺服器的工具（mcp__voicecue_cu__*），不開檔案、終端機、上網等內建工具。
      進度從 stream-json 裡的工具呼叫讀出來；按停止時先建立停止檔（MCP 伺服器拒絕再動），再結束 claude。
"""
from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

from .cli_brain import (LOGIN_HINT, NOT_FOUND_HINT, WORK_DIR, _child_env, _decode, _looks_like_login_problem,
                        _Proc, resolve_executable)
from .config import APP_DIR
from .cu_engine import (CU_EFFORT, EXCEL_HINT_OFF, EXCEL_HINT_ON, EXEC_SYSTEM, PLAN_SYSTEM, OnEvent, Plan,
                        exec_user_text, parse_plan, plan_user_text)
from .cu_mcp import SERVER_NAME

TOOL_PREFIX = f"mcp__{SERVER_NAME}__"
CLI_LONG_EDGE = 1280   # 透過 Claude Code 傳圖片，小一點比較穩


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _stdin_msg(content: list[dict]) -> bytes:
    msg = {"type": "user", "message": {"role": "user", "content": content}}
    return (json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8")


def _common_argv(exe: str, system_file: Path, model: str, effort: str) -> list[str]:
    argv = [exe, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
            "--no-session-persistence", "--strict-mcp-config", "--system-prompt-file", str(system_file)]
    if effort:
        argv += ["--effort", effort]
    if model:
        argv += ["--model", model]
    return argv


def plan_argv(exe: str, system_file: Path, model: str = "", effort: str = CU_EFFORT) -> list[str]:
    return _common_argv(exe, system_file, model, effort) + ["--tools", ""]


def exec_argv(exe: str, system_file: Path, mcp_file: Path, model: str = "", effort: str = CU_EFFORT,
              max_turns: int = 80) -> list[str]:
    return _common_argv(exe, system_file, model, effort) + [
        "--mcp-config", str(mcp_file), "--tools", "", "--allowedTools", f"mcp__{SERVER_NAME}",
        "--max-turns", str(max_turns)]


def mcp_config(cfg_file: Path, python_exe: str | None = None) -> dict:
    py = python_exe or sys.executable
    return {"mcpServers": {SERVER_NAME: {
        "type": "stdio", "command": py, "args": ["-m", "voicecue.cu_mcp", "--config", str(cfg_file)],
        "env": {"PYTHONPATH": str(APP_DIR), "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}}}}


def _env() -> dict:
    env = _child_env(drop_api_keys=True)
    env.setdefault("MAX_MCP_OUTPUT_TOKENS", "60000")  # 截圖比較大，放寬 Claude Code 的工具輸出上限
    env.setdefault("MCP_TIMEOUT", "30000")
    return env


def plan_cli(command: str, model: str, request: str, screenshot_b64: str, media_type: str,
             excel_text: str = "", cancel: threading.Event | None = None,
             timeout: float = 120.0) -> tuple[Plan | None, str, str]:
    """回傳 (計畫或 None, 實際模型, 錯誤訊息)。"""
    exe = resolve_executable(command or "claude")
    if not exe:
        return None, "", NOT_FOUND_HINT
    sys_file = _write(WORK_DIR / "cu-plan-system.txt", PLAN_SYSTEM)
    content = [{"type": "image", "source": {"type": "base64", "media_type": media_type, "data": screenshot_b64}},
               {"type": "text", "text": plan_user_text(request, excel_text)}]
    cancel = cancel or threading.Event()
    try:
        proc = _Proc(plan_argv(exe, sys_file, model), _stdin_msg(content), cancel, _env(), timeout)
    except OSError as e:
        return None, "", f"沒辦法執行 claude：{e}"
    used, texts, result = "", [], None
    for raw in proc.lines():
        d = _parse(raw)
        if not d:
            continue
        t = d.get("type")
        if t == "system" and d.get("model"):
            used = str(d["model"])
        elif t == "assistant":
            msg = d.get("message") or {}
            if msg.get("model") == "<synthetic>":
                continue
            texts += [b.get("text", "") for b in msg.get("content") or [] if isinstance(b, dict) and b.get("type") == "text"]
        elif t == "result":
            result = d
    code = proc.wait()
    if cancel.is_set():
        return None, used, "已取消"
    if proc.killed:
        return None, used, "claude 想太久，已停掉。"
    if result is not None and (result.get("is_error") or result.get("subtype") not in (None, "success")):
        text = str(result.get("result") or "")
        return None, used, LOGIN_HINT if _looks_like_login_problem(text) else "claude 回報錯誤：" + text[:200]
    text = str((result or {}).get("result") or "") or "".join(texts)
    if not text:
        tail = proc.err_tail()
        return None, used, LOGIN_HINT if _looks_like_login_problem(tail) else f"claude 沒有回任何東西（結束碼 {code}）。{tail}"
    return parse_plan(text, request), used, ""


def _parse(raw: bytes) -> dict | None:
    line = _decode(raw).strip()
    if not line.startswith("{"):
        return None
    try:
        return json.loads(line)
    except ValueError:
        return None


def execute_cli(command: str, model: str, plan: Plan, server_cfg: dict, on_event: OnEvent,
                stop: threading.Event, run_dir: Path | None = None, python_exe: str | None = None) -> None:
    """照計畫動手（Claude Code + 我們的 MCP 伺服器）。結果都透過 on_event 送出。

    server_cfg：給 cu_mcp 的設定（screen、max_steps、max_minutes、excel、backup_dir…），
    這裡會補上 stop_file 和 long_edge。
    """
    exe = resolve_executable(command or "claude")
    if not exe:
        on_event("error", NOT_FOUND_HINT)
        return
    run_dir = Path(run_dir or (WORK_DIR / "cu-run"))
    run_dir.mkdir(parents=True, exist_ok=True)
    stop_file = run_dir / "STOP"
    reason_file = run_dir / "STOPPED_REASON"
    for f in (stop_file, reason_file):
        try:
            f.unlink()
        except OSError:
            pass
    cfg = dict(server_cfg)
    cfg["stop_file"] = str(stop_file)
    cfg.setdefault("long_edge", CLI_LONG_EDGE)
    cfg.setdefault("image_format", "JPEG")
    cfg_file = _write(run_dir / "server.json", json.dumps(cfg, ensure_ascii=False))
    mcp_file = _write(run_dir / "mcp.json", json.dumps(mcp_config(cfg_file, python_exe), ensure_ascii=False))
    hint = EXCEL_HINT_ON if cfg.get("excel") else EXCEL_HINT_OFF
    sys_file = _write(run_dir / "system.txt", EXEC_SYSTEM.replace("{excel_hint}", hint))
    max_steps = int(cfg.get("max_steps", 30))
    timeout = float(cfg.get("max_minutes", 10)) * 60 + 60

    kill = threading.Event()

    def watch_stop():  # 使用者按停止：先放停止檔，給 MCP 伺服器一點時間回「已停止」，再結束 claude
        while not kill.is_set():
            if stop.wait(0.2):
                try:
                    stop_file.write_text("stop", encoding="utf-8")
                except OSError:
                    pass
                time.sleep(1.5)
                kill.set()
                return
    threading.Thread(target=watch_stop, daemon=True).start()

    argv = exec_argv(exe, sys_file, mcp_file, model, max_turns=max_steps * 2 + 10)
    try:
        proc = _Proc(argv, _stdin_msg([{"type": "text", "text": exec_user_text(plan)}]), kill, _env(), timeout)
    except OSError as e:
        kill.set()
        on_event("error", f"沒辦法執行 claude：{e}")
        return
    on_event("status", "Claude 正在看畫面…")
    actions = 0
    result = None
    last_text = ""
    mcp_failed = ""
    for raw in proc.lines():
        d = _parse(raw)
        if not d:
            continue
        t = d.get("type")
        if t == "system" and d.get("subtype") == "init":
            if d.get("model"):
                on_event("model", str(d["model"]))
            for srv in d.get("mcp_servers") or []:
                if isinstance(srv, dict) and srv.get("name") == SERVER_NAME and srv.get("status") not in (None, "connected"):
                    mcp_failed = str(srv.get("status"))
        elif t == "assistant":
            msg = d.get("message") or {}
            if msg.get("model") == "<synthetic>":
                continue
            for b in msg.get("content") or []:
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "tool_use":
                    name = str(b.get("name", ""))
                    short = name[len(TOOL_PREFIX):] if name.startswith(TOOL_PREFIX) else name
                    if short == "report_progress":
                        inp = b.get("input") or {}
                        try:
                            on_event("progress", (int(inp.get("step", 0)), int(inp.get("total", 0)),
                                                  str(inp.get("text", ""))[:120]))
                        except (TypeError, ValueError):
                            pass
                    else:
                        actions += 1
                        on_event("action", (actions, short))
                elif b.get("type") == "text" and b.get("text"):
                    last_text = b["text"]
        elif t == "result":
            result = d
    code = proc.wait()
    kill.set()
    if stop.is_set():
        on_event("stopped", "你按了停止")
        return
    try:
        limit_reason = reason_file.read_text(encoding="utf-8").strip()
    except OSError:
        limit_reason = ""
    if mcp_failed:
        on_event("error", f"computer-use 工具沒有接上（{mcp_failed}）。請看 voicecue.log。")
        return
    if proc.killed:
        on_event("stopped", "超過時間上限，已停下")
        return
    if result is None:
        tail = proc.err_tail()
        on_event("error", LOGIN_HINT if _looks_like_login_problem(tail) else f"claude 中途結束（結束碼 {code}）。{tail}")
        return
    sub = result.get("subtype")
    text = str(result.get("result") or "") or last_text
    if sub == "error_max_turns":
        on_event("stopped", "來回次數到上限，已停下")
    elif result.get("is_error") or sub not in (None, "success"):
        on_event("error", LOGIN_HINT if _looks_like_login_problem(text) else "claude 回報錯誤：" + (text[:200] or str(sub)))
    elif limit_reason:
        on_event("stopped", limit_reason)
    else:
        on_event("done", text or "完成。")
