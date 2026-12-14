"""把 computer-use 模式接到主程式：判斷要不要動手、列計畫、確認、動手、進度、停止。

主程式（app.Controller）只要：
    self.cu = CuController(self)
    if self.cu.wants(text): self.cu.start(text); return
    F9 → self.cu.stop()
"""
from __future__ import annotations

import logging
import re
import threading
import time

from PySide6.QtCore import QObject, Signal

from . import config
from .computer_use import ActionExecutor, ScreenRect, StopGuard
from .cu_engine import CU_EFFORT, CuSession, Plan, execute_api, is_action_request, make_plan_api
from .cu_panel import CuPlanPanel, CuProgressPanel

log = logging.getLogger("voicecue")

BACKUP_DIR = config.APP_DIR / "cu-backups"
UNSUPPORTED = ("computer-use 模式需要 Claude：到 ⚙ → 大腦 選「本機 Claude Code」或「Claude API 金鑰」。"
               "OpenAI、本地模型和其他命令列工具不支援這個模式。")


class _Signals(QObject):
    event = Signal(int, str, object)    # (第幾次, 種類, 資料)
    planned = Signal(int, object, str, str, bool)  # (第幾次, Plan 或 None, 實際模型, 錯誤, Excel 有沒有開)


def physical_monitor(screen) -> dict:
    """Qt 螢幕 → mss 的實體像素範圍（找不到就用 Qt 的換算）。"""
    g = screen.geometry()
    dpr = screen.devicePixelRatio()
    x, y, w, h = g.x(), g.y(), int(round(g.width() * dpr)), int(round(g.height() * dpr))
    try:
        import mss
        with mss.mss() as sct:
            best = None
            for m in sct.monitors[1:]:
                score = (m["left"] == x and m["top"] == y) * 2 + (m["width"] == w and m["height"] == h)
                if best is None or score > best[0]:
                    best = (score, m)
            if best and best[0] > 0:
                m = best[1]
                return {"left": m["left"], "top": m["top"], "width": m["width"], "height": m["height"]}
    except Exception:
        pass
    return {"left": x, "top": y, "width": w, "height": h}


def virtual_origin() -> tuple[int, int]:
    try:
        import mss
        with mss.mss() as sct:
            m = sct.monitors[0]
            return int(m["left"]), int(m["top"])
    except Exception:
        return 0, 0


def excel_available(s) -> bool:
    if not getattr(s, "cu_excel", True):
        return False
    from .cu_excel import pywin32_available
    return pywin32_available()


START_WORDS = {"開始", "開始吧", "開始動手", "動手", "執行", "照這樣做", "就這樣做", "可以開始"}
CANCEL_WORDS = {"取消", "算了", "不要了", "不用了", "停止"}


class CuController:
    def __init__(self, ctl):
        self.ctl = ctl
        self.sig = _Signals()
        self.sig.event.connect(self._on_event)
        self.sig.planned.connect(self._on_planned)
        self.plan_panel = CuPlanPanel(ctl.s.font_family)
        self.progress = CuProgressPanel(ctl.s.font_family)
        self.plan_panel.accepted.connect(self._on_accept)
        self.plan_panel.rejected.connect(self._on_reject)
        self.plan_panel.closed.connect(self._on_result_closed)
        self.plan_panel.reviseRequested.connect(self._on_revise_button)
        self.run_id = 0
        self.state = "idle"            # idle / planning / confirm / running
        self.next_is_cu = False        # 按了 computer-use 熱鍵：下一句一定交給它
        self.stop_event = threading.Event()
        self.plan: Plan | None = None
        self.excel_open = False
        self.started = 0.0
        self.backup_note = ""
        self.request = ""              # 原本的要求
        self.extras: list[str] = []    # 看了步驟之後的補充
        self.revise_armed = False

    # ---- 判斷
    @property
    def s(self):
        return self.ctl.s

    def busy(self) -> bool:
        return self.state != "idle"

    def wants(self, text: str) -> bool:
        if not self.s.cu_enabled:
            return False
        if self.next_is_cu:
            self.next_is_cu = False
            return True
        return is_action_request(text)

    def arm_next(self) -> None:
        if not self.s.cu_enabled:
            self.ctl.bar.set_status("computer-use 模式沒打開（⚙ → computer-use）")
            return
        self.next_is_cu = not self.next_is_cu
        self.ctl.bar.set_status("下一句會交給 computer-use 動手" if self.next_is_cu else "取消：下一句照常補充")

    def engine_name(self) -> str:
        s = self.s
        from . import modelinfo
        if s.brain == "cli":
            return f"用：雲端・Claude Code（claude -p）・{modelinfo.short_claude(s.cli_model) or 'Claude Code 預設模型'}"
        if s.brain == "claude":
            return f"用：雲端・Claude API 金鑰・{modelinfo.short_claude(s.claude_model)}"
        return ""

    def screen(self):
        screens = self.ctl.app.screens()
        idx = int(self.s.cu_screen) if int(self.s.cu_screen) >= 0 else int(self.s.screen_index)
        return screens[min(max(0, idx), len(screens) - 1)]

    def _rect(self, long_edge: int) -> ScreenRect:
        m = physical_monitor(self.screen())
        return ScreenRect(m["left"], m["top"], m["width"], m["height"], long_edge=long_edge)

    # ---- 看了步驟之後：補充修改、用說的開始／取消
    def takes_followup(self) -> bool:
        """列步驟中或等你按開始時，下一句話是對這次計畫的補充（或說「開始」「取消」）。"""
        return self.state in ("planning", "confirm")

    def followup(self, text: str) -> None:
        word = re.sub(r"[\s，。,.！!？?、~～]+", "", text)
        if self.state == "confirm" and word in START_WORDS:
            log.info("computer-use #%d 用說的開始：%r", self.run_id, text)
            self.plan_panel.close_panel()
            self._on_accept()
            return
        if self.state == "planning" and word in START_WORDS:
            self.ctl.bar.set_status("computer-use：還在想步驟，列好之後再說「開始」或按「開始」")
            return
        if word in CANCEL_WORDS:
            log.info("computer-use #%d 用說的取消：%r", self.run_id, text)
            self.stop("你說了取消")
            return
        self.revise(text)

    def revise(self, extra: str) -> None:
        """保留原本的要求和上一版步驟，加上你的補充重新列步驟。"""
        extra = extra.strip()
        if not extra or not self.request:
            return
        prev = self.plan if self.state == "confirm" else None
        self.stop_event.set()           # 還在想的那一次作廢
        self.state = "idle"
        self.revise_armed = False
        self.extras.append(extra)
        log.info("computer-use #%d 補充修改：%r", self.run_id, extra)
        self.start(self.request, prev_plan=prev, _revising=True)

    def full_request(self) -> str:
        if not self.extras:
            return self.request
        return self.request + "（補充：" + "；".join(self.extras) + "）"

    def planning_text(self, prev_plan) -> str:
        if not self.extras:
            return self.request
        parts = [self.request]
        if prev_plan is not None and prev_plan.steps:
            parts.append("（補充修改）你上一版列的步驟：\n" + prev_plan.as_text())
        parts.append("使用者看了之後補充：" + "；".join(f"「{e}」" for e in self.extras)
                     + "。請照補充修改步驟，補充沒提到的部分維持原本的做法。")
        return "\n\n".join(parts)

    def _on_revise_button(self) -> None:
        if self.state != "confirm":
            return
        self.revise_armed = True
        self.ctl.bar.set_status("computer-use：按住 F8 說要改哪裡，例如「圖改成折線圖」")

    def _on_result_closed(self) -> None:
        if self.state == "idle":
            self.ctl.bar.set_status("準備好了：按住 F8 說話")

    # ---- 第一步：列計畫
    def start(self, text: str, prev_plan=None, _revising: bool = False) -> None:
        if self.busy():
            self.ctl.bar.set_status("computer-use 還在進行中，先按 F9 停止")
            return
        if not _revising:
            self.request = text.strip()
            self.extras = []
        plan_text = self.planning_text(prev_plan)
        shown = f"{self.request}\n補充：" + "；".join(self.extras) if self.extras else self.request
        s = self.s
        if s.brain not in ("cli", "claude"):
            self.ctl.overlay.show_error(UNSUPPORTED, hide_after_ms=12000)
            return
        key = config.get_secret("claude") if s.brain == "claude" else ""
        if s.brain == "claude" and not key:
            self.ctl.overlay.show_error("還沒輸入 Claude 金鑰：按控制條的 ⚙ → 大腦，貼上金鑰。", hide_after_ms=10000)
            return
        self.ctl.overlay.hide_now()
        self.run_id += 1
        rid = self.run_id
        self.state = "planning"
        self.stop_event = threading.Event()
        geo = self.screen().geometry()
        self.plan_panel.show_planning(shown, self.engine_name(), geo)
        self.ctl.bar.set_status("computer-use：照你的補充重新想步驟…" if self.extras else "computer-use：正在想步驟…")
        log.info("computer-use #%d 列計畫：%r（%s）", rid, plan_text, s.brain)
        full = self.full_request()
        stop_event = self.stop_event
        cli = s.brain == "cli"
        rect = self._rect(1280 if cli else 1568)
        want_excel = excel_available(s)

        def work():
            from .computer_use import MssCapturer
            plan, used, err, excel_open = None, "", "", False
            try:
                ex = ActionExecutor(rect, StopGuard(max_steps=0, max_minutes=0), capturer=MssCapturer(),
                                    image_format="JPEG" if cli else "PNG")
                shot = ex.screenshot()
                excel_text = ""
                if want_excel:
                    from .cu_excel import ExcelController
                    xl = ExcelController(BACKUP_DIR)
                    try:
                        excel_text = xl.info()
                        excel_open = True
                    except Exception as e:
                        log.info("computer-use：沒有讀到 Excel（%s）", e)
                    finally:
                        xl.close()
                if cli:
                    from .cu_cli import plan_cli
                    plan, used, err = plan_cli(s.cli_command, s.cli_model, plan_text, shot.image_b64,
                                               shot.media_type, excel_text, cancel=stop_event)
                else:
                    import anthropic
                    client = anthropic.Anthropic(api_key=key, timeout=120.0, max_retries=1)
                    plan, used = make_plan_api(client, s.claude_model, plan_text, shot.image_b64,
                                               shot.media_type, excel_text, CU_EFFORT)
            except Exception as e:
                log.exception("computer-use 列計畫失敗")
                from .cu_engine import _api_error_text
                err = _api_error_text(e)
            if plan is not None:
                plan.request = full      # 動手時用乾淨的「要求＋補充」，不帶上一版步驟
            self.sig.planned.emit(rid, plan, used, err, excel_open)
        threading.Thread(target=work, daemon=True).start()

    def _on_planned(self, rid: int, plan, used: str, err: str, excel_open: bool) -> None:
        if rid != self.run_id or self.state != "planning":
            return
        if used:
            self.ctl.on_model_seen(used)
        geo = self.screen().geometry()
        if err or plan is None:
            self.state = "idle"
            self.plan_panel.show_result("computer-use：沒辦法列出步驟", err or "沒有拿到計畫。", "", geo)
            self.ctl.bar.set_status("computer-use：" + (err or "沒有拿到計畫")[:60])
            return
        if not plan.can_do:
            self.state = "idle"
            self.plan_panel.show_result("computer-use：這個我不動手", plan.summary or "這件事不適合自動操作。",
                                        "需要的話請自己操作，或換個說法再試。", geo)
            self.ctl.bar.set_status("computer-use：這次沒有列出步驟，沒有動你的電腦")
            return
        self.plan = plan
        self.excel_open = excel_open
        self.state = "confirm"
        if excel_open:
            excel_note = "Excel：用 Excel 內建介面直接改（快），第一次修改前會先備份原檔到 cu-backups 資料夾。"
        elif excel_available(self.s):
            excel_note = "Excel 沒有開著，會用看畫面點滑鼠的方式操作。"
        else:
            excel_note = "沒有 Excel 加速（pywin32 沒裝或已關閉），會用看畫面點滑鼠的方式操作，比較慢。"
        limits = f"上限：{self.s.cu_max_steps} 個動作、{self.s.cu_max_minutes} 分鐘。"
        self.plan_panel.show_plan(plan, self.engine_name(), excel_note, limits, geo, revised=bool(self.extras))
        self.ctl.bar.set_status("computer-use：按「開始」才動手；不滿意按住 F8 說要改哪")
        log.info("computer-use #%d 計畫：%s｜%s", rid, plan.summary, " / ".join(plan.steps))

    def _on_reject(self) -> None:
        self.stop_event.set()
        self.state = "idle"
        self.revise_armed = False
        self.ctl.bar.set_status("computer-use：已取消，沒有動你的電腦")
        log.info("computer-use #%d 取消", self.run_id)

    # ---- 第二步：動手
    def _on_accept(self) -> None:
        if self.state != "confirm" or self.plan is None:
            return
        s = self.s
        rid = self.run_id
        self.state = "running"
        self.started = time.monotonic()
        self.backup_note = ""
        plan = self.plan
        geo = self.screen().geometry()
        self.progress.start(len(plan.steps), geo)
        self.ctl.bar.set_cu_running(True)
        self.ctl.bar.set_status("computer-use 動手中（F9 停止）")
        log.info("computer-use #%d 開始動手", rid)
        emit = lambda k, d: self.sig.event.emit(rid, k, d)  # noqa: E731
        stop = self.stop_event
        cli = s.brain == "cli"
        rect = self._rect(1280 if cli else 1568)
        origin = virtual_origin()
        use_excel = self.excel_open

        def work():
            time.sleep(0.4)  # 讓確認面板先收起來
            try:
                from .computer_use import PynputInput
                inp = PynputInput()
                inp.press_keys(["esc"])  # 清掉 Excel 被 F8 打開的「延伸選取」或編輯狀態
                if cli:
                    from .cu_cli import execute_cli
                    cfg = {"screen": [rect.left, rect.top, rect.width, rect.height], "long_edge": rect.long_edge,
                           "virtual_origin": list(origin), "max_steps": int(s.cu_max_steps),
                           "max_minutes": float(s.cu_max_minutes), "excel": use_excel,
                           "backup_dir": str(BACKUP_DIR)}
                    execute_cli(s.cli_command, s.cli_model, plan, cfg, emit, stop)
                    if use_excel:
                        emit("backup", _newest_backup())
                else:
                    import anthropic
                    from .cu_excel import ExcelController
                    guard = StopGuard(max_steps=int(s.cu_max_steps), max_minutes=float(s.cu_max_minutes), stop=stop)
                    ex = ActionExecutor(rect, guard, inp=inp, virtual_origin=origin)
                    xl = ExcelController(BACKUP_DIR) if use_excel else None
                    session = CuSession(ex, emit, excel=xl)
                    client = anthropic.Anthropic(api_key=config.get_secret("claude"), timeout=180.0, max_retries=2)
                    try:
                        execute_api(client, s.claude_model, plan, session)
                    finally:
                        if xl is not None:
                            if xl.backup_path:
                                emit("backup", str(xl.backup_path))
                            xl.close()
            except Exception as e:
                log.exception("computer-use 動手失敗")
                emit("error", f"{type(e).__name__}：{e}")
        threading.Thread(target=work, daemon=True).start()

    def stop(self, reason: str = "你按了停止") -> bool:
        """F9／控制條停止。回傳 True 表示真的停了東西。"""
        if self.state == "idle":
            if self.plan_panel.mode == "result":
                self.plan_panel.close_panel()
                return True
            return False
        log.info("computer-use #%d 停止：%s", self.run_id, reason)
        self.stop_event.set()
        if self.state in ("planning", "confirm"):
            self.plan_panel.close_panel()
            self.state = "idle"
            self.ctl.bar.set_status("computer-use：已取消，沒有動你的電腦")
        else:
            self.progress.set_status("正在停下…")
            self.ctl.bar.set_status("computer-use：正在停下…")
        return True

    # ---- 進度事件（主執行緒）
    def _on_event(self, rid: int, kind: str, data) -> None:
        if rid != self.run_id:
            return
        if kind == "progress":
            step, total, text = data
            self.progress.set_progress(step, total, text)
            self.ctl.bar.set_status(f"computer-use 步驟 {step}/{total}：{text}")
            log.info("computer-use 步驟 %s/%s：%s", step, total, text)
        elif kind == "action":
            n, name = data
            self.progress.set_action(n, name)
            log.info("computer-use 動作 %s：%s", n, name)
        elif kind == "status":
            self.progress.set_status(str(data))
        elif kind == "model":
            self.ctl.on_model_seen(str(data))
        elif kind == "backup":
            if data:
                self.backup_note = f"原檔備份：{data}"
        elif kind in ("done", "stopped", "error"):
            self._finish(kind, str(data or ""))

    def _finish(self, kind: str, text: str) -> None:
        if self.state != "running":
            return
        self.state = "idle"
        self.progress.finish()
        self.ctl.bar.set_cu_running(False)
        mins = (time.monotonic() - self.started) / 60
        title = {"done": "computer-use：做完了", "stopped": "computer-use：已停下",
                 "error": "computer-use：出錯了，已停下"}[kind]
        note = f"花了 {mins:.1f} 分鐘、{self.progress.actions} 個動作。沒有存檔，請檢查後自己存。"
        if self.backup_note:
            note += "\n" + self.backup_note
        self.plan_panel.show_result(title, text, note, self.screen().geometry())
        self.ctl.bar.set_status(title.replace("computer-use：", "computer-use "))
        log.info("computer-use #%d 結束（%s）：%s", self.run_id, kind, text[:200])


def _newest_backup() -> str:
    try:
        files = sorted(BACKUP_DIR.glob("*"), key=lambda p: p.stat().st_mtime, reverse=True)
        if files and time.time() - files[0].stat().st_mtime < 3600:
            return str(files[0])
    except OSError:
        pass
    return ""
