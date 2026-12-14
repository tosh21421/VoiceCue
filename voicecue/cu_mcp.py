"""給 Claude Code（claude -p）用的小型 MCP 伺服器：把截圖、滑鼠鍵盤、Excel、進度回報包成工具。

由 cu_cli.py 自動啟動，不用自己開：
    python -m voicecue.cu_mcp --config <設定檔.json>
設定檔內容：screen [左, 上, 寬, 高]、long_edge、virtual_origin、max_steps、max_minutes、
stop_file（這個檔案出現就停）、excel（要不要開 Excel 工具）、backup_dir。

協定：MCP（JSON-RPC 2.0，一行一個訊息，走 stdin/stdout）。只實作用得到的：
initialize、tools/list、tools/call、ping。輸出只有協定訊息，其他東西寫到 stderr。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .computer_use import ActionExecutor, ActionResult, ScreenRect, StopGuard, StopRequested
from .cu_engine import PROGRESS_TOOL

SERVER_NAME = "voicecue_cu"
PROTOCOL = "2025-06-18"

_COORD = {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2,
          "description": "[x, y]，截圖上的像素位置"}
_MODS = {"type": "string", "description": "同時按住的修飾鍵，例如 shift、ctrl、ctrl+shift（可省略）"}


def computer_tool_specs(shot_w: int, shot_h: int) -> list[dict]:
    size = f"截圖大小 {shot_w}x{shot_h}，座標都用截圖上的像素。"
    click = {"type": "object", "properties": {"coordinate": _COORD, "text": _MODS}}
    return [
        {"name": "screenshot", "description": "截目前螢幕。" + size,
         "inputSchema": {"type": "object", "properties": {}}},
        {"name": "zoom", "description": "放大看一塊區域（字太小時用）。region 是截圖座標 [x1, y1, x2, y2]。",
         "inputSchema": {"type": "object", "properties": {
             "region": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4}},
             "required": ["region"]}},
        {"name": "left_click", "description": "左鍵點一下。" + size, "inputSchema": click},
        {"name": "right_click", "description": "右鍵點一下。", "inputSchema": click},
        {"name": "middle_click", "description": "中鍵點一下。", "inputSchema": click},
        {"name": "double_click", "description": "左鍵點兩下。", "inputSchema": click},
        {"name": "triple_click", "description": "左鍵點三下。", "inputSchema": click},
        {"name": "left_click_drag", "description": "按住左鍵從 start_coordinate 拖到 coordinate。",
         "inputSchema": {"type": "object", "properties": {"start_coordinate": _COORD, "coordinate": _COORD},
                         "required": ["start_coordinate", "coordinate"]}},
        {"name": "mouse_move", "description": "移動滑鼠。",
         "inputSchema": {"type": "object", "properties": {"coordinate": _COORD}, "required": ["coordinate"]}},
        {"name": "left_mouse_down", "description": "按下左鍵不放。",
         "inputSchema": {"type": "object", "properties": {"coordinate": _COORD}}},
        {"name": "left_mouse_up", "description": "放開左鍵。",
         "inputSchema": {"type": "object", "properties": {"coordinate": _COORD}}},
        {"name": "cursor_position", "description": "目前滑鼠位置（截圖座標）。",
         "inputSchema": {"type": "object", "properties": {}}},
        {"name": "scroll", "description": "捲動。scroll_direction：up/down/left/right。",
         "inputSchema": {"type": "object", "properties": {
             "scroll_direction": {"type": "string", "enum": ["up", "down", "left", "right"]},
             "scroll_amount": {"type": "integer"}, "coordinate": _COORD, "text": _MODS},
             "required": ["scroll_direction"]}},
        {"name": "type", "description": "打字（可以打中文）。",
         "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}},
        {"name": "key", "description": "按鍵或組合鍵，例如 Return、Escape、ctrl+c、ctrl+shift+Down。",
         "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}, "repeat": {"type": "integer"}},
                         "required": ["text"]}},
        {"name": "hold_key", "description": "按住某個鍵幾秒。",
         "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}, "duration": {"type": "number"}},
                         "required": ["text", "duration"]}},
        {"name": "wait", "description": "等幾秒（等程式反應）。",
         "inputSchema": {"type": "object", "properties": {"duration": {"type": "number"}}, "required": ["duration"]}},
    ]


class FileStopGuard(StopGuard):
    """主程式按停止時會建立 stop_file；每個動作前都檢查。"""

    def __init__(self, stop_file: str = "", **kw):
        super().__init__(**kw)
        self.stop_file = Path(stop_file) if stop_file else None

    def check(self) -> None:
        if self.stop_file is not None and self.stop_file.exists():
            self.request("你按了停止")
        super().check()


def _to_mcp(res: ActionResult) -> dict:
    if res.has_image:
        content = [{"type": "image", "data": res.image_b64, "mimeType": res.media_type}]
    else:
        content = [{"type": "text", "text": res.text or "OK"}]
    out = {"content": content}
    if res.is_error:
        out["isError"] = True
    return out


class CuMcpServer:
    def __init__(self, executor: ActionExecutor, excel=None):
        self.executor = executor
        self.excel = excel
        self.stopped_reason = ""

    def _note_stop(self, reason: str) -> None:
        """把停下的原因寫到停止檔旁邊，主程式就知道是「超過上限」還是「你按了停止」。"""
        sf = getattr(self.executor.guard, "stop_file", None)
        if sf is not None:
            try:
                sf.with_name("STOPPED_REASON").write_text(reason, encoding="utf-8")
            except OSError:
                pass

    def tools(self) -> list[dict]:
        w, h = self.executor.screen.shot_size
        out = computer_tool_specs(w, h)
        out.append({"name": PROGRESS_TOOL["name"], "description": PROGRESS_TOOL["description"],
                    "inputSchema": PROGRESS_TOOL["input_schema"]})
        if self.excel is not None:
            from .cu_excel import TOOL_SPECS
            out += [{"name": t["name"], "description": t["description"], "inputSchema": t["input_schema"]}
                    for t in TOOL_SPECS]
        return out

    def call(self, name: str, args: dict) -> dict:
        if self.stopped_reason:
            return _to_mcp(ActionResult(text=f"已停止：{self.stopped_reason}。不要再呼叫工具，直接結束。",
                                        is_error=True))
        try:
            if name == "report_progress":
                return _to_mcp(ActionResult(text="OK"))
            if name in ActionExecutor.TOOLS:
                return _to_mcp(self.executor.run(name, args))
            if self.excel is not None and name.startswith("excel_"):
                self.executor.guard.count_step()
                return _to_mcp(self.excel.run_tool(name, args))
            return _to_mcp(ActionResult(text=f"Error: 不認得的工具 {name}", is_error=True))
        except StopRequested as e:
            self.stopped_reason = str(e)
            self._note_stop(str(e))
            return _to_mcp(ActionResult(text=f"已停止：{e}。不要再呼叫工具，直接結束。", is_error=True))

    def handle(self, msg: dict) -> dict | None:
        """處理一個 JSON-RPC 訊息；通知（沒有 id）回 None。"""
        mid = msg.get("id")
        method = msg.get("method", "")
        params = msg.get("params") or {}
        if mid is None:
            return None  # notifications/initialized 等
        if method == "initialize":
            ver = params.get("protocolVersion") or PROTOCOL
            result = {"protocolVersion": ver, "capabilities": {"tools": {"listChanged": False}},
                      "serverInfo": {"name": SERVER_NAME, "version": "0.7.0"}}
        elif method == "tools/list":
            result = {"tools": self.tools()}
        elif method == "tools/call":
            result = self.call(params.get("name", ""), params.get("arguments") or {})
        elif method == "ping":
            result = {}
        else:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"不支援 {method}"}}
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    def serve(self, inp=None, out=None) -> None:
        inp = inp or sys.stdin.buffer
        out = out or sys.stdout.buffer
        for raw in inp:
            line = raw.decode("utf-8", "replace").strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            try:
                resp = self.handle(msg)
            except Exception as e:  # 不讓伺服器整個掛掉
                resp = {"jsonrpc": "2.0", "id": msg.get("id"), "error": {"code": -32603, "message": str(e)}}
            if resp is not None:
                out.write((json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8"))
                out.flush()


def build_from_config(cfg: dict, capturer=None, inp=None, excel_app=None) -> CuMcpServer:
    if cfg.get("test_fakes"):  # 只給自動測試用：不動真的滑鼠鍵盤
        from .computer_use import FakeCapturer, FakeInput
        capturer, inp = capturer or FakeCapturer(), inp or FakeInput()
    l, t, w, h = cfg["screen"]
    screen = ScreenRect(int(l), int(t), int(w), int(h), long_edge=int(cfg.get("long_edge", 1280)))
    guard = FileStopGuard(cfg.get("stop_file", ""), max_steps=int(cfg.get("max_steps", 30)),
                          max_minutes=float(cfg.get("max_minutes", 10)))
    ex = ActionExecutor(screen, guard, capturer=capturer, inp=inp,
                        virtual_origin=tuple(cfg.get("virtual_origin", (0, 0))),
                        image_format=cfg.get("image_format", "JPEG"))
    excel = None
    if cfg.get("excel"):
        from .cu_excel import ExcelController
        excel = ExcelController(Path(cfg.get("backup_dir", ".")), app=excel_app)
    return CuMcpServer(ex, excel)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    a = ap.parse_args(argv)
    cfg = json.loads(Path(a.config).read_text(encoding="utf-8"))
    server = build_from_config(cfg)
    try:
        server.serve()
    finally:
        if server.excel is not None:
            server.excel.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
