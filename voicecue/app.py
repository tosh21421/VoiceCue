"""主程式：把熱鍵、收音、語音轉文字、讀簡報、模型、補充框串在一起。"""
from __future__ import annotations

import logging
import sys
import threading
import time

from PySide6.QtCore import QObject, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from . import __version__, capture, config, planner
from . import kb_summary
from . import skills as skill_mod
from . import style as reply_style
from .brain import BrainRequest, ClaudeBrain, DemoBrain, LocalBrain
from .cli_brain import ClaudeCliBrain, CustomCliBrain
from .controlbar import ControlBar
from .frame import ScreenFrame
from .kb import KnowledgeBase, cache_dir_for, clean_query, is_weak_query
from .prompts import keyword_prompt
from .overlay import OverlayBox
from .region import parse_page, parse_region
from .search_intent import parse_search

log = logging.getLogger("voicecue")


class Bridge(QObject):
    """背景執行緒 → 主執行緒的傳話筒（Qt 訊號會自動排隊到主執行緒）。"""
    action = Signal(str)
    status = Signal(str)
    transcript = Signal(int, str)
    brainEvent = Signal(int, str, object)
    deckLoaded = Signal(object, str)
    kbIndexed = Signal(int, str)
    kbChanged = Signal(str)           # 背景發現資料夾有檔案改過（說明文字）
    summaryDone = Signal(str)         # AI 摘要做完或停下來（說明文字；空字串 = 正常做完）
    modelSeen = Signal(str)           # 大腦回報實際用到的模型
    modelInfo = Signal(str, str)      # 控制條上的模型那一行（文字、說明）


def screen_rect_physical(screen) -> tuple[int, int, int, int]:
    g = screen.geometry()
    dpr = screen.devicePixelRatio()
    return g.x(), g.y(), int(round(g.width() * dpr)), int(round(g.height() * dpr))


def grab_for_screen(screen) -> bytes | None:
    """截目標螢幕。Qt 的座標是邏輯像素，mss 是實體像素，所以挑最吻合的那個 mss 螢幕。"""
    try:
        import mss
        x, y, w, h = screen_rect_physical(screen)
        with mss.mss() as sct:
            mons = sct.monitors[1:]
            best = None
            for m in mons:
                score = (m["left"] == x and m["top"] == y) * 2 + (m["width"] == w and m["height"] == h)
                if best is None or score > best[0]:
                    best = (score, m)
            m = best[1] if best and best[0] > 0 else {"left": x, "top": y, "width": w, "height": h}
        return capture.grab_screen_jpeg(m["left"], m["top"], m["width"], m["height"])
    except Exception as e:
        log.warning("截圖失敗：%s", e)
        return None


class Controller:
    def __init__(self, app: QApplication):
        self.app = app
        self.s = config.Settings.load()
        self.bridge = Bridge()
        self.overlay = OverlayBox(self.s.font_family, self.s.transparency)
        self.bar = ControlBar(self.s.transparency, self.s.font_family)
        self.bar.set_bar_transparency(self.s.bar_transparency)
        self.bar.set_shot_state(self.s.send_screenshot, self._hotkey_label(self.s.hotkey_toggle_shot))
        self.frame = ScreenFrame()
        self.tray = None
        self.skills, self.skill_problems = skill_mod.load_skills(extra=self.s.skill_dirs)
        self.deck = None
        self.stt = None
        self.stt_ready = False
        self.recorder = None
        self.hotkeys = None
        self.req_id = 0
        self.cancel = threading.Event()
        self.cur = {}
        self.pending_shot: bytes | None = None
        self.last_slide: int | None = None   # 上一題模型說畫面在第幾頁
        self.slide_area: dict = {}          # 螢幕 → 上一題模型看出的投影片範圍（像素）
        self.kb = KnowledgeBase(cache_dir_for(config.APP_DIR))
        self.kb_ready = threading.Event()
        self.kb_ready.set()
        self.kb_gen = 0
        self.summary_store = kb_summary.SummaryStore(cache_dir_for(config.APP_DIR))
        self.kb.summary_lookup = self.summary_store.get
        self.summary_cancel = threading.Event()
        self.summary_running = False
        self.summary_session_done = 0       # 這次開程式已經補了幾個檔的摘要
        self.summary_skip_session = False   # 這次開程式先不做摘要（確認視窗按了「這次先不要」）
        self.summary_failed = ""            # 上次停下來的原因（同一次開程式不一直重試）
        self.summary_box = None             # 正在問「要不要寫摘要」的視窗
        self.started = False
        self.last_scan = 0.0
        self.rescan_timer = QTimer(); self.rescan_timer.timeout.connect(self.check_kb_changes)
        self.fuse = QTimer(); self.fuse.setSingleShot(True); self.fuse.timeout.connect(self._fuse_blown)
        self.actual_model: dict = {}        # (大腦, 設定的模型/網址) → 實際回答的模型
        self.local_probe: dict = {}         # 本機伺服器網址 → 問到的資訊

        b = self.bridge
        b.action.connect(self.on_action)
        b.status.connect(self.bar.set_status)
        b.transcript.connect(self.on_transcript)
        b.brainEvent.connect(self.on_brain_event)
        b.deckLoaded.connect(self.on_deck_loaded)
        b.kbIndexed.connect(self.on_kb_indexed)
        b.kbChanged.connect(self.on_kb_changed)
        b.summaryDone.connect(self.on_summary_done)
        b.modelSeen.connect(self.on_model_seen)
        b.modelInfo.connect(self.bar.set_model)
        self.bar.pathsDropped.connect(self.on_paths_dropped)
        self.bar.transparencyChanged.connect(self.overlay.set_transparency)
        self.bar.transparencyCommitted.connect(self.save_transparency)
        self.bar.testRequested.connect(self.test_box)
        self.bar.settingsRequested.connect(self.open_settings)
        self.bar.quitRequested.connect(self.quit)
        self.bar.moved.connect(self.save_bar_pos)
        self.bar.dismissRequested.connect(lambda: self.on_action("dismiss"))
        self.bar.pinRequested.connect(lambda: self.on_action("pin"))
        self.bar.shotToggled.connect(self.set_screenshot)
        self.bar.hideRequested.connect(lambda: self.set_bar_visible(False))
        self.overlay.stateChanged.connect(self.bar.set_box_state)
        from .cu_controller import CuController
        self.cu = CuController(self)
        self.bar.cuStopRequested.connect(lambda: self.cu.stop("你按了控制條的「停止動手」"))
        self.bar.set_cu_enabled(self.s.cu_enabled)
        from .meeting import MeetingController
        self.meeting = MeetingController(self)
        self.bar.meetingRequested.connect(self.toggle_meeting_panel)
        from .mode_controller import ModeController
        self.modes = ModeController(self)
        self.bar.modesRequested.connect(self.show_modes_menu)

    def cue_mode(self):
        from . import modes as M
        return next((m for m in M.normalize(self.s.modes, self.s) if m.builtin == "cue"), None)

    def build_modes_menu(self, menu: QMenu) -> None:
        """控制條「模式」和工作列圖示共用的選單：每個模式一列，按了開始／停止。"""
        from . import modes as M
        menu.clear()
        for m in M.normalize(self.s.modes, self.s):
            if m.builtin == "cue":
                label = f"{m.name}（{M.describe_trigger(m)}）"
                a = QAction(label, menu)
                a.setEnabled(False)
                menu.addAction(a)
                continue
            if not m.enabled:
                continue
            on = self.modes.running(m.id)
            a = QAction(f"{'■ 停止' if on else '● 開始'}　{m.name}　（{M.describe_trigger(m)}）", menu)
            a.triggered.connect(lambda _=False, mid=m.id: self.modes.toggle(mid))
            menu.addAction(a)
        menu.addSeparator()
        a = QAction("新增或修改模式…", menu)
        a.triggered.connect(lambda: self.open_settings(tab="模式"))
        menu.addAction(a)

    def show_modes_menu(self, pos=None):
        menu = QMenu()
        self.build_modes_menu(menu)
        self._modes_menu = menu
        menu.popup(pos) if pos is not None else menu.popup(self.bar.mapToGlobal(self.bar.rect().bottomLeft()))

    def toggle_meeting_panel(self):
        if self.meeting.panel.isVisible():
            self.meeting.close()
        else:
            self.meeting.show_panel()

    # ------------------------------------------------------------ 啟動
    def start(self):
        self.started = True
        self._place_bar()
        self._make_tray()
        if self.s.bar_start_hidden and self.tray is not None:
            self.bar.hide()
        else:
            self.bar.show()
        self.bar.set_status(f"v{__version__}　準備中…")
        if self.skill_problems:
            log.warning("技能讀不了：%s", "；".join(self.skill_problems))
        log.info("技能：%s", "、".join(sk.name for sk in self.skills) or "（沒有）")
        self.apply_frame_mode()
        self.load_stt()
        self.load_deck()
        self.index_kb()
        self.apply_rescan()
        self.start_hotkeys()
        self.refresh_model_label(probe=True)

    # ------------------------------------------------------------ 控制條、工作列圖示、截圖開關
    @staticmethod
    def _hotkey_label(combo: str) -> str:
        return "+".join(p.strip().capitalize() if len(p.strip()) > 1 else p.strip().upper()
                        for p in (combo or "").split("+") if p.strip()) or "（沒設定）"

    def _make_tray(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        pm = QPixmap(64, 64)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(QColor("#e8251a")); p.setPen(Qt.NoPen)
        p.drawRoundedRect(4, 4, 56, 56, 14, 14)
        p.setBrush(QColor("#ffffff"))
        p.drawRoundedRect(24, 12, 16, 26, 8, 8)     # 麥克風
        p.drawRect(30, 40, 4, 10)
        p.drawRect(22, 48, 20, 4)
        p.end()
        self.tray = QSystemTrayIcon(QIcon(pm))
        self.tray.setToolTip("講了就幫你（點一下顯示／隱藏控制條）")
        menu = QMenu()
        self._act_bar = QAction("顯示控制條", menu)
        self._act_bar.triggered.connect(lambda: self.set_bar_visible(not self.bar.isVisible()))
        self._act_shot = QAction("附上螢幕截圖", menu)
        self._act_shot.setCheckable(True)
        self._act_shot.setChecked(bool(self.s.send_screenshot))
        self._act_shot.triggered.connect(lambda checked: self.set_screenshot(bool(checked)))
        self._act_frame = QAction("截圖提示框（螢幕邊緣的紅線）", menu)
        self._act_frame.setCheckable(True)
        self._act_frame.setChecked(self.s.shot_frame != "off")
        self._act_frame.triggered.connect(lambda checked: self.set_frame_enabled(bool(checked)))
        self._act_cu = QAction("computer-use 模式（讓 Claude 動手操作）", menu)
        self._act_cu.setCheckable(True)
        self._act_cu.setChecked(bool(self.s.cu_enabled))
        self._act_cu.triggered.connect(lambda checked: self.set_cu_enabled(bool(checked)))
        act_meet = QAction("會議小抄（名詞解釋、回答別人的問題）", menu)
        act_meet.triggered.connect(lambda: self.meeting.show_panel())
        self._tray_modes = QMenu("模式（翻譯、研討會、自訂）", menu)
        self._tray_modes.aboutToShow.connect(lambda: self.build_modes_menu(self._tray_modes))
        act_settings = QAction("設定…", menu)
        act_settings.triggered.connect(lambda: self.open_settings())
        act_quit = QAction("結束", menu)
        act_quit.triggered.connect(self.quit)
        for a in (self._act_bar, self._act_shot, self._act_frame, self._act_cu, act_meet):
            menu.addAction(a)
        menu.addMenu(self._tray_modes)
        for a in (act_settings, act_quit):
            menu.addAction(a)
        menu.aboutToShow.connect(lambda: self._act_bar.setText("隱藏控制條" if self.bar.isVisible() else "顯示控制條"))
        self.tray.setContextMenu(menu)
        self._tray_menu = menu
        self.tray.activated.connect(
            lambda r: self.set_bar_visible(not self.bar.isVisible()) if r == QSystemTrayIcon.Trigger else None)
        self.tray.show()

    def set_bar_visible(self, visible: bool):
        if visible:
            self.bar.show()
            self.bar.raise_()
            return
        self.bar.hide()
        hint = f"控制條藏起來了，按 {self._hotkey_label(self.s.hotkey_toggle_bar)}"
        if self.tray is not None:
            hint += " 或點工作列右下角的圖示叫回來"
            self.tray.showMessage("講了就幫你", hint, QSystemTrayIcon.Information, 3000)
        log.info(hint)

    def set_screenshot(self, on: bool):
        self.s.send_screenshot = bool(on)
        self.s.save()
        self.bar.set_shot_state(on, self._hotkey_label(self.s.hotkey_toggle_shot))
        if self.tray is not None:
            self._act_shot.setChecked(bool(on))
        if on:
            self.bar.set_status("附上螢幕截圖：開（框住的螢幕會一起送出）")
            if self.s.shot_frame != "off":
                self.frame.set_sticky(self.s.shot_frame == "always")
                self.frame.flash(self.target_screen().geometry())
        else:
            self.frame.hide_now()
            self.bar.set_status("附上螢幕截圖：關（只送簡報文字和你說的話）")

    def set_frame_enabled(self, on: bool):
        """提示框單獨開關；打開時回到上次的顯示方式（沒有就用「按住 F8 時」）。"""
        if on:
            self.s.shot_frame = getattr(self, "_last_frame_mode", "talk")
        else:
            if self.s.shot_frame != "off":
                self._last_frame_mode = self.s.shot_frame
            self.s.shot_frame = "off"
        self.s.save()
        if self.tray is not None:
            self._act_frame.setChecked(on)
        self.apply_frame_mode()
        self.bar.set_status("截圖提示框：" + ("開" if on else "關"))

    def apply_frame_mode(self):
        always = self.s.send_screenshot and self.s.shot_frame == "always"
        self.frame.set_sticky(always)
        if always:
            self.frame.show_on(self.target_screen().geometry())
        else:
            self.frame.hide_now()

    def target_screen(self):
        screens = self.app.screens()
        return screens[min(max(0, int(self.s.screen_index)), len(screens) - 1)]

    def _place_bar(self):
        self.bar.adjustSize()
        x, y = (self.s.control_bar_pos + [-1, -1])[:2]
        g = self.app.primaryScreen().availableGeometry()
        if x < 0 or y < 0 or not any(sc.geometry().contains(x + 10, y + 10) for sc in self.app.screens()):
            x, y = g.right() - self.bar.width() - 24, g.bottom() - self.bar.height() - 24
        self.bar.move(x, y)

    def start_hotkeys(self):
        from .hotkeys import GlobalHotkeys
        cue = self.cue_mode()
        talk = self.s.hotkey_talk if (cue is None or cue.enabled) else ""
        binds = {"talk": talk, "dismiss": self.s.hotkey_dismiss, "pin": self.s.hotkey_pin,
                 "more_transparent": self.s.hotkey_more_transparent,
                 "less_transparent": self.s.hotkey_less_transparent,
                 "toggle_bar": self.s.hotkey_toggle_bar, "toggle_shot": self.s.hotkey_toggle_shot}
        if (self.s.hotkey_cu or "").strip():
            binds["cu"] = self.s.hotkey_cu
        for name in ("meet_answer", "meet_glossary"):
            combo = (getattr(self.s, "hotkey_" + name, "") or "").strip()
            if combo:
                binds[name] = combo
        mode_binds, mode_holds = self.modes.hotkey_bindings()
        for name, combo in mode_binds.items():
            binds.setdefault(name, combo)
        try:
            self.hotkeys = GlobalHotkeys(binds, self.bridge.action.emit, ["talk"] + mode_holds)
            bad = getattr(self.hotkeys.matcher, "bad", [])
            if bad:
                log.warning("這些熱鍵寫法不對，先不用：%s", bad)
                self.bar.set_status(f"有 {len(bad)} 個熱鍵寫法不對，先不用（⚙ 裡改）")
            self.hotkeys.start()
        except Exception as e:
            log.exception("熱鍵啟動失敗")
            self.bar.set_status(f"熱鍵啟動失敗：{e}")

    def load_stt(self):
        from . import stt
        if self.s.stt_backend == "groq":
            self.stt = stt.GroqWhisper(config.get_secret("groq"), self.s.hotwords)
        else:
            self.stt = stt.LocalWhisper(self.s.stt_model, self.s.stt_device, self.s.hotwords)
        self.apply_deck_terms()
        self.stt_ready = False

        def work():
            self.bridge.status.emit("語音模型載入中…（第一次會久一點）")
            try:
                t = time.perf_counter()
                note = self.stt.load()
                self.stt_ready = True
                log.info("語音模型就緒：%s，%.1f 秒", note, time.perf_counter() - t)
                key = self.s.hotkey_talk.upper()
                self.bridge.status.emit(f"準備好了：按住 {key} 說話（語音：{note}）")
            except Exception as e:
                log.exception("語音模型載入失敗")
                self.bridge.status.emit(f"語音模型載入失敗：{e}")
        threading.Thread(target=work, daemon=True).start()

    def load_deck(self):
        path = self.s.pptx_path

        def work():
            if not path:
                self.bridge.deckLoaded.emit(None, "")
                return
            try:
                from .deck import load_deck
                d = load_deck(path)
                import os
                self.bridge.deckLoaded.emit(d, f"已讀：{os.path.basename(path)}（{len(d.slides)} {d.unit}）")
            except Exception as e:
                log.exception("讀簡報失敗")
                self.bridge.deckLoaded.emit(None, f"讀不到簡報檔：{e}")
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------ 指定資料夾
    def index_kb(self):
        folders = list(self.s.kb_folders)
        self.kb_gen += 1
        gen = self.kb_gen
        if not folders:
            self.kb_ready.set()
            return
        self.kb_ready.clear()
        ready = self.kb_ready

        def work():
            t = time.perf_counter()
            try:
                n_files, n_chunks = self.kb.build(folders)
                msg = f"資料夾索引好了：{n_files} 個檔、{n_chunks} 段"
                notes = []
                if self.kb.skipped:
                    notes.append(f"{len(self.kb.skipped)} 個讀不了")
                    log.info("讀不了的檔：%s", "；".join(self.kb.skipped[:50]))
                if self.kb.limits:
                    notes.append("；".join(self.kb.limits))
                    log.info("索引上限：%s", "；".join(self.kb.limits))
                if notes:
                    msg += f"（{'；'.join(notes)}，詳見 voicecue.log）"
                log.info("%s，%.1f 秒", msg, time.perf_counter() - t)
            except Exception as e:
                log.exception("資料夾索引失敗")
                msg = f"資料夾索引失敗：{e}"
            ready.set()
            self.bridge.kbIndexed.emit(gen, msg)
        self.bridge.status.emit("正在整理指定資料夾…")
        threading.Thread(target=work, daemon=True).start()

    def on_kb_indexed(self, gen: int, msg: str):
        if gen == self.kb_gen:
            self.bar.set_status(msg)
            QTimer.singleShot(1500, self.maybe_summarize)

    # ---------- 1.1.0：檔案改了自動重讀 ----------
    def apply_rescan(self):
        mins = max(0, int(self.s.kb_rescan_minutes or 0))
        if mins:
            self.rescan_timer.start(mins * 60 * 1000)
        else:
            self.rescan_timer.stop()

    def check_kb_changes(self):
        """背景看一下資料夾：只比檔名、大小、修改時間；有改過才重建（沒改過的檔直接用快取，不重讀）。"""
        if not self.s.kb_folders or not self.kb_ready.is_set():
            return
        self.last_scan = time.monotonic()
        folders = list(self.s.kb_folders)

        def work():
            try:
                a, c, r = self.kb.changes(folders)
            except Exception as e:
                log.warning("檢查資料夾失敗：%s", e)
                return
            if a or c or r:
                parts = [f"新增 {a}" if a else "", f"改過 {c}" if c else "", f"刪掉 {r}" if r else ""]
                msg = "資料夾有檔案變動（" + "、".join(p for p in parts if p) + " 個），重讀改過的檔…"
                log.info(msg)
                self.bridge.kbChanged.emit(msg)
        threading.Thread(target=work, daemon=True).start()

    def on_kb_changed(self, msg: str):
        if self.kb_ready.is_set():
            self.bar.set_status(msg)
            self.index_kb()

    # ---------- 1.1.0：AI 一句話摘要 ----------
    def summary_model_text(self) -> str:
        from . import modelinfo
        info = self.local_probe.get(self.s.local_url) if self.s.brain == "local" else None
        return modelinfo.label_from_settings(self.s, info.get("server", "") if info else "",
                                             self.actual_model.get(self._model_key(), ""))

    def summary_is_local(self) -> bool:
        from . import modelinfo
        return self.s.brain == "local" and modelinfo.where_text(self.s.local_url) == "本機"

    def maybe_summarize(self, ask: bool = True):
        """索引好了之後：有開 AI 摘要、有還沒寫摘要的檔，就用目前的大腦在背景補。"""
        s = self.s
        if (not self.started or not s.kb_summary_enabled or self.summary_running or self.summary_skip_session
                or self.summary_failed or self.summary_box is not None or not s.kb_folders
                or not self.kb_ready.is_set()):
            return
        room = max(0, int(s.kb_summary_max_files or 0) - self.summary_session_done)
        items = kb_summary.pending(self.kb, self.summary_store)
        if not items:
            return
        if s.brain == "demo":
            self.bar.set_status("示範模式不寫 AI 摘要（設定選了真的大腦才會寫）")
            return
        if not room:
            log.info("這次開程式的 AI 摘要已達上限，還有 %d 個檔下次再補", len(items))
            return
        if self.make_brain(quiet=True) is None:
            return
        todo = items[:room]
        if s.kb_summary_confirmed:
            self.start_summary(self.make_brain(quiet=True), todo, len(items))
        elif ask:
            self.confirm_summary(len(items), len(todo))

    def confirm_summary(self, total: int, now: int):
        """第一次送檔案內容前問一次（不擋住其他操作；回答後才開始）。"""
        from PySide6.QtWidgets import QCheckBox
        model = self.summary_model_text()
        if self.summary_is_local():
            where = "用的是你電腦上的本機模型，檔案內容不會離開這台電腦。"
        else:
            where = ("用的是雲端模型：每個檔開頭約 1200 字會送到那家服務。"
                     "資料夾裡有機密資料的話，建議改用本機模型，或按「關掉 AI 摘要」。")
        more = f"這次先寫前 {now} 個，其餘下次開程式再補。" if now < total else ""
        box = QMessageBox()              # 不掛在控制條底下：控制條是深色樣式，掛上去字會看不清楚
        box.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        box.setWindowTitle("AI 一句話摘要")
        box.setIcon(QMessageBox.Question)
        box.setText(f"要請 AI 替資料夾裡的 {total} 個檔各寫一句摘要嗎？")
        box.setInformativeText("\n".join(x for x in (f"模型：{model}", where, more,
                                                    "之後只補新增或改過的檔。摘要只存在你電腦的 .kb-cache 資料夾。") if x))
        cb = QCheckBox("以後不用問（設定裡隨時可以關掉 AI 摘要）")
        box.setCheckBox(cb)
        go = box.addButton("寫摘要", QMessageBox.AcceptRole)
        box.addButton("這次先不要", QMessageBox.RejectRole)
        off = box.addButton("關掉 AI 摘要", QMessageBox.DestructiveRole)
        box.setWindowModality(Qt.NonModal)

        def answered(btn):
            self.summary_box_closing = box   # 按鈕還在處理中：先留著參照，不然視窗會在自己的訊號裡被刪掉而當掉
            self.summary_box = None
            box.hide()
            if btn is go:
                self.answer_summary("go", cb.isChecked())
            elif btn is off:
                self.answer_summary("off")
            else:
                self.answer_summary("later")
        box.buttonClicked.connect(answered)
        self.summary_box = box
        box.show()

    def answer_summary(self, choice: str, remember: bool = False):
        s = self.s
        if choice == "off":
            s.kb_summary_enabled = False
            s.save()
            self.bar.set_status("已關掉 AI 摘要（設定裡可以再打開）")
            return
        if choice != "go":
            self.summary_skip_session = True
            self.bar.set_status("這次先不寫 AI 摘要")
            return
        if remember:
            s.kb_summary_confirmed = True
            s.save()
        items = kb_summary.pending(self.kb, self.summary_store)
        room = max(0, int(s.kb_summary_max_files or 0) - self.summary_session_done)
        brain = self.make_brain(quiet=True)
        if items and room and brain is not None and not self.summary_running:
            self.start_summary(brain, items[:room], len(items))

    def start_summary(self, brain, items: list, total: int):
        self.summary_running = True
        self.summary_cancel = threading.Event()
        cancel = self.summary_cancel
        model = self.summary_model_text()
        log.info("AI 摘要開始：%d 個檔（還沒寫的共 %d 個），模型：%s", len(items), total, model)
        emit = self.bridge.status.emit

        def work():
            emit(f"AI 摘要 0/{len(items)}…（設定裡可以關掉）")
            done, err = kb_summary.summarize(
                self.kb, self.summary_store, brain, items, cancel,
                progress=lambda n, t: emit(f"AI 摘要 {n}/{t}…（設定裡可以關掉）"), model=model)
            self.summary_session_done += len(items) if not err else done
            if cancel.is_set():
                self.bridge.summaryDone.emit("cancel")
            elif err:
                self.bridge.summaryDone.emit(f"AI 摘要停下來了：{err}（已寫好 {done} 個）")
            else:
                self.bridge.summaryDone.emit(f"AI 摘要好了：{done} 個檔")
        threading.Thread(target=work, daemon=True).start()

    def on_summary_done(self, msg: str):
        self.summary_running = False
        if msg == "cancel":
            self.bar.set_status("AI 摘要已停止")
            return
        if msg.startswith("AI 摘要停下來"):
            self.summary_failed = msg
        log.info(msg)
        self.bar.set_status(msg + "，更新索引…")
        self.index_kb()          # 讓摘要搜得到、目錄裡看得到（沒改過的檔走快取，很快）

    def stop_summary(self):
        if self.summary_running:
            self.summary_cancel.set()

    def on_paths_dropped(self, paths: list):
        """拖到控制條上的檔案／資料夾。"""
        import os
        files = [p for p in paths if os.path.isfile(p)]
        dirs = [p for p in paths if os.path.isdir(p)]
        decks = [p for p in files if os.path.splitext(p)[1].lower() in (".pptx", ".pdf", ".docx", ".ppt")]
        others = [p for p in files if p not in decks]
        if decks:
            self.s.pptx_path = decks[0]
            self.s.save()
            self.bar.set_status(f"讀取中：{os.path.basename(decks[0])}")
            self.load_deck()
        added = [d for d in dirs if d not in self.s.kb_folders]
        if added:
            self.s.kb_folders = list(self.s.kb_folders) + added
            self.s.save()
            self.index_kb()
        elif dirs and not decks:
            self.bar.set_status("這個資料夾已經在搜尋清單裡了")
        if others and not decks and not dirs:
            self.bar.set_status("這種檔不能當簡報；要當參考資料，請把它所在的資料夾拖進來")

    def apply_deck_terms(self):
        """把簡報上的術語交給語音辨識（設定裡可以關掉）。"""
        if self.stt is None:
            return
        from .deck import deck_terms
        terms = deck_terms(self.deck) if self.s.auto_hotwords else ""
        self.stt.deck_terms = terms
        if terms:
            log.info("自動專有名詞：%s", terms)

    def on_deck_loaded(self, deck, msg):
        self.deck = deck
        self.apply_deck_terms()
        if msg:
            self.bar.set_status(msg)
        brain = self.make_brain(quiet=True)
        if isinstance(brain, ClaudeCliBrain):
            def warm_cli():
                t = time.perf_counter()
                err = brain.prewarm(deck)
                if err:
                    log.warning("claude CLI 預熱失敗：%s", err)
                    self.bridge.status.emit(err)
                else:
                    log.info("claude CLI 預熱完成 %.1f 秒", time.perf_counter() - t)
                if brain.last_model:
                    self.bridge.modelSeen.emit(brain.last_model)
            threading.Thread(target=warm_cli, daemon=True).start()
        if isinstance(brain, ClaudeBrain):
            def warm():
                t = time.perf_counter()
                try:
                    brain.prewarm(deck)
                    log.info("Claude 預熱完成 %.1f 秒", time.perf_counter() - t)
                except Exception as e:
                    log.warning("Claude 預熱失敗：%s", e)
            threading.Thread(target=warm, daemon=True).start()

    # ------------------------------------------------------------ 顯示目前用哪個模型
    def _model_key(self):
        s = self.s
        return (s.brain, {"cli": s.cli_model, "claude": s.claude_model, "local": s.local_url + "|" + s.local_model,
                          "openai": s.openai_url + "|" + s.openai_model, "cli_custom": s.cli_custom_command}.get(s.brain, ""))

    def on_model_seen(self, name: str):
        """收到實際模型名稱（空字串 = 只重畫）。一定在主執行緒跑。"""
        if name:
            key = self._model_key()
            if self.actual_model.get(key) != name:
                log.info("實際回答的模型：%s", name)
            self.actual_model[key] = name
            self.refresh_model_label()

    def refresh_model_label(self, probe: bool = False):
        from . import modelinfo
        s = self.s
        actual = self.actual_model.get(self._model_key(), "")
        info = self.local_probe.get(s.local_url) if s.brain == "local" else None
        server = info.get("server", "") if info else ""
        text = modelinfo.label_from_settings(s, server, actual)
        if s.brain == "local":
            tip = modelinfo.local_detail_text(info, s.local_model) if info else f"網址：{s.local_url}"
        elif s.brain in ("cli", "claude"):
            tip = "雲端：問題和（有打開的話）截圖會送到 Anthropic 的伺服器。"
            if actual and actual != (s.cli_model if s.brain == "cli" else s.claude_model):
                tip += f"\n實際回答的是 {actual}（設定寫的是 {(s.cli_model or 'Claude Code 預設') if s.brain == 'cli' else s.claude_model}）。"
        elif s.brain == "openai":
            host = __import__("urllib.parse").parse.urlsplit(s.openai_url).hostname or s.openai_url
            tip = f"雲端：問題和（有打開的話）截圖會送到 {host}。\n網址：{s.openai_url}"
        else:
            tip = ""
        self.bar.set_model(text, tip)
        if probe and s.brain == "local":
            url = s.local_url

            def work():
                try:
                    res = modelinfo.probe_local(url)
                except Exception as e:  # 不影響主流程
                    log.warning("問本機伺服器失敗：%s", e)
                    return
                self.local_probe[url] = res
                log.info("本機伺服器：%s；載入：%s", res.get("server"), res.get("loaded"))
                if res.get("loaded") and not self.s.local_model:
                    self.bridge.modelSeen.emit(res["loaded"].split(",")[0].strip())
                else:
                    self.bridge.modelSeen.emit("")  # 空字串 = 只要重畫那一行
            threading.Thread(target=work, daemon=True).start()

    def make_brain(self, quiet: bool = False, brain: str | None = None):
        """brain 有給就用那個大腦（會議模式可以另外選），沒給就用設定裡的。"""
        s = self.s
        which = brain or s.brain
        if which == "demo":
            return DemoBrain()
        if which == "cli":
            cfg = (s.cli_command, s.cli_model, s.claude_effort, s.web_timeout_seconds)
            if getattr(self, "_cli", None) is None or self._cli_cfg != cfg:
                self._cli = ClaudeCliBrain(s.cli_command, s.cli_model, s.claude_effort, True,
                                           web_timeout=s.web_timeout_seconds)
                self._cli_cfg = cfg
            return self._cli
        if which == "cli_custom":
            return CustomCliBrain(s.cli_custom_command)
        if which == "local":
            return LocalBrain(s.local_url, s.local_model, config.get_secret("local"), s.local_vision,
                              timeout=s.timeout_seconds)
        if which == "openai":
            okey = config.get_secret("openai")
            if not okey or not s.openai_model:
                if not quiet:
                    raise RuntimeError("OpenAI 還沒設定好：按控制條的 ⚙ → 大腦，貼上金鑰並選模型。")
                return None
            return LocalBrain(s.openai_url, s.openai_model, okey, s.openai_vision, timeout=s.timeout_seconds)
        key = config.get_secret("claude")
        if not key:
            if not quiet:
                raise RuntimeError("還沒輸入 Claude 金鑰：按控制條的 ⚙ → 大腦，貼上金鑰。")
            return None
        cfg = (key, s.claude_model, s.claude_effort, s.web_timeout_seconds)
        if getattr(self, "_claude", None) is None or self._claude_cfg != cfg:
            self._claude = ClaudeBrain(key, s.claude_model, s.claude_effort, web_timeout=s.web_timeout_seconds)
            self._claude_cfg = cfg
        return self._claude

    def timeout_for_brain(self, web: bool = False) -> int:
        if self.s.brain in ("cli", "cli_custom"):
            base = int(self.s.cli_timeout_seconds)
        else:
            base = int(self.s.timeout_seconds)
        if web and self.s.brain in ("cli", "claude"):
            return max(base, int(self.s.web_timeout_seconds))
        return base

    # ------------------------------------------------------------ 熱鍵
    def set_cu_enabled(self, on: bool):
        self.s.cu_enabled = bool(on)
        self.s.save()
        self.bar.set_cu_enabled(self.s.cu_enabled)
        if self.tray is not None:
            self._act_cu.setChecked(self.s.cu_enabled)
        if not on and self.cu.busy():
            self.cu.stop("你關掉了 computer-use 模式")
        self.bar.set_status("computer-use 模式：開（說「幫我…」會先列步驟給你確認）" if on
                            else "computer-use 模式：關")
        log.info("computer-use 模式：%s", "開" if on else "關")

    def on_action(self, name: str):
        if self.modes.on_action(name):
            return
        if name == "talk_down":
            if self.cu.state == "running":
                self.bar.set_status("computer-use 動手中；要停請按 F9")
                return
            self.begin_talk()
        elif name == "talk_up":
            self.end_talk()
        elif name == "cu":
            self.cu.arm_next()
        elif name == "meet_answer":
            self.meeting.toggle_answer()
        elif name == "meet_glossary":
            self.meeting.toggle_glossary()
        elif name == "dismiss":
            if self.cu.stop("你按了 F9"):
                return
            self.cancel_current()
            self.overlay.hide_now()
            self.bar.set_status("已收起")
        elif name == "pin":
            if self.overlay.mode == "hidden":
                self.bar.set_status("目前畫面上沒有補充框")
                return
            pinned = self.overlay.toggle_pin()
            self.bar.set_status("已留住，按「收起」或 F9 關掉" if pinned else "取消留住，稍後自動收起")
            if not pinned and self.overlay.mode == "content":
                self.overlay.finish(self.s.auto_hide_seconds)
            elif not pinned and self.overlay.mode == "error":
                self.overlay._hide_timer.start(5000)
        elif name == "toggle_bar":
            self.set_bar_visible(not self.bar.isVisible())
        elif name == "toggle_shot":
            self.set_screenshot(not self.s.send_screenshot)
        elif name in ("more_transparent", "less_transparent"):
            step = config.TRANSPARENCY_STEP * (1 if name == "more_transparent" else -1)
            v = config.clamp_transparency(self.s.transparency + step)
            self.bar.set_transparency(v)
            self.overlay.set_transparency(v)
            self.save_transparency(v)

    def cancel_current(self):
        self.cancel.set()
        self.fuse.stop()

    def begin_talk(self):
        self.cancel_current()
        self.overlay.hide_now()
        self.pending_shot = None
        from .audio import Recorder
        try:
            self.recorder = Recorder(self.s.mic_device)
            self.recorder.start()
        except Exception as e:
            log.exception("麥克風開啟失敗")
            self.recorder = None
            self.bar.set_status(f"麥克風開不起來：{e}")
            return
        self.bar.set_status("🎙 錄音中…放開就送出")
        self.t_talk = time.perf_counter()
        if not self.s.send_screenshot:
            return
        if self.s.shot_frame != "off":
            self.frame.show_on(self.target_screen().geometry())
        # 趁講話的時候截圖（舊的補充框已經收起），不佔回饋時間
        QTimer.singleShot(250, self._grab_now)

    def _grab_now(self):
        if self.recorder is None or not self.s.send_screenshot:
            return
        scr = self.target_screen()
        threading.Thread(target=lambda: setattr(self, "pending_shot", grab_for_screen(scr)), daemon=True).start()

    def end_talk(self):
        if self.s.shot_frame == "talk":
            self.frame.hide_now()
        rec, self.recorder = self.recorder, None
        if rec is None:
            return
        audio = rec.stop()
        secs = len(audio) / 16000
        if secs < 0.4:
            self.bar.set_status("太短了，按住久一點再講")
            return
        if not self.stt_ready:
            self.bar.set_status("語音模型還在載入，請稍等再試")
            return
        self.req_id += 1
        rid = self.req_id
        self.cancel = threading.Event()
        self.cur = {"t0": time.perf_counter(), "audio_s": secs}
        self.bar.set_status("辨識中…")

        def work():
            try:
                text = self.stt.transcribe(audio)
            except Exception as e:
                log.exception("語音辨識失敗")
                self.bridge.status.emit(f"語音辨識失敗：{e}")
                return
            self.bridge.transcript.emit(rid, text)
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------ 主流程
    def on_transcript(self, rid: int, text: str):
        if rid != self.req_id:
            return
        c = self.cur
        c["t_stt"] = time.perf_counter() - c["t0"]
        if not text.strip():
            self.bar.set_status("沒聽清楚，再說一次")
            return
        self.bar.set_status(f"你說的是：{text}")
        if self.cu.takes_followup():
            log.info("computer-use 補充：%r", text)
            self.cu.followup(text)
            return
        if self.cu.wants(text):
            log.info("交給 computer-use：%r", text)
            self.cu.start(text)
            return
        region = parse_region(text)
        page = parse_page(text)
        scr = self.target_screen()
        g = scr.geometry()
        skey = (g.x(), g.y(), g.width(), g.height())
        plan = planner.plan_pending(region, page, self.deck, g.width(), g.height(),
                                    area_px=self.slide_area.get(skey))
        c.update(region=region, page=page, plan=plan, screen=scr, got_text=False)
        self.overlay.show_pending(self._to_global(plan.rect, g), text)
        try:
            brain = self.make_brain()
        except RuntimeError as e:
            self.overlay.show_error(str(e), hide_after_ms=10000)
            return
        intent = parse_search(text, self.s.kb_folders, self.s.kb_always)
        web_blocked = intent.web and not self.s.allow_web
        if web_blocked:
            intent.web = False
        skill = skill_mod.resolve(self.s.default_skill, text, self.skills)
        style = reply_style.from_words(text) or (skill.style if skill and skill.style else None) \
            or reply_style.resolve(self.s.reply_style, "")
        shot = self.pending_shot if self.s.send_screenshot else None
        req = BrainRequest(text, region.label if region else None, page, shot, self.deck,
                           intent=intent if intent.any else None, kb_configured=bool(self.s.kb_folders),
                           style=style, style_note=reply_style.clean_note(self.s.style_note),
                           skill_name=skill.name if skill else "", skill_text=skill.prompt_text() if skill else "")
        if skill:
            self.bar.set_status(f"你說的是：{text}（技能：{skill.name}）")
        log.info("請求 #%d：%r 位置=%s 頁=%s 截圖=%s 對齊=%s 搜尋=%s 風格=%s 技能=%s 辨識 %.2f 秒", rid, text,
                 region.label if region else None, page, bool(shot), plan.snapped,
                 intent.describe() or "無", req.style, skill.name if skill else "無", c["t_stt"])
        if web_blocked:
            self.bar.set_status("設定裡關掉了上網，這次只查資料夾／簡報")
        cancel = self.cancel
        c["web"] = req.web
        self.fuse.start(self.timeout_for_brain(req.web) * 1000)
        emit = lambda k, d: self.bridge.brainEvent.emit(rid, k, d)  # noqa: E731

        def work():
            try:
                if intent.folder and self.s.kb_folders:
                    emit("status", "正在查資料夾…")
                    ready = self.kb_ready.wait(10)
                    if not ready:
                        log.info("資料夾索引還沒好，先用目前有的")
                    t = time.perf_counter()
                    if getattr(intent, "overview", False):
                        q = clean_query(text)          # 問資料夾有什麼：不用先挑關鍵詞，直接看目錄
                    else:
                        q = self.folder_query(brain, text, region, page, shot, cancel, emit)
                    if cancel.is_set():
                        return
                    req.sources = self.kb.search(q, intent.folder_names or None, k=5) if q else []
                    if getattr(intent, "overview", False) or not req.sources:
                        req.folder_map = self.kb.folder_map(intent.folder_names or None, query=q, max_chars=3000)
                    log.info("資料夾搜尋 %r：%d 段，附目錄 %d 字，%.2f 秒 %s", q, len(req.sources), len(req.folder_map),
                             time.perf_counter() - t, [f"{h.name}/{h.where}/{h.score:.1f}" for h in req.sources])
                    emit("status", self.folder_note(q, req.sources, ready, req.folder_map,
                                                    getattr(intent, "overview", False))
                         + ("，接著上網找…" if req.web else ""))
                    if self.s.kb_rescan_minutes and time.monotonic() - self.last_scan > 30:
                        self.check_kb_changes()        # 順便在背景看一下有沒有改過的檔（下一題就用新的）
                elif req.web:
                    emit("status", "準備上網搜尋…")
                if cancel.is_set():
                    return
                brain.generate(req, emit, cancel)
            except Exception as e:
                log.exception("生成失敗")
                self.bridge.brainEvent.emit(rid, "error", f"生成失敗：{e}")
        threading.Thread(target=work, daemon=True).start()

    # ---------- 查資料夾 ----------
    def slide_context(self, page: int | None, region) -> str:
        """那一頁（講者說的那一塊）的簡報文字，拿來補強太短的搜尋句。"""
        s = self.deck.slide(page) if self.deck and page else None
        if not s:
            return ""
        parts = []
        if region and s.shapes:
            from .geometry import grow
            rx, ry, rw, rh = grow(region.rect, 0.25)
            for sh in s.shapes:
                cx, cy = sh.rect[0] + sh.rect[2] / 2, sh.rect[1] + sh.rect[3] / 2
                if sh.text and rx <= cx <= rx + rw and ry <= cy <= ry + rh:
                    parts.append(sh.text)
        if not parts:
            parts = [s.title, s.body[:200]] + [sh.text for sh in s.shapes if sh.text][:3]
        return " ".join(p.replace("\n", " ") for p in parts if p)[:200]

    def folder_query(self, brain, text, region, page, shot, cancel, emit) -> str:
        """決定拿什麼去搜尋資料夾。講者沒講要找什麼時（只說「搜尋相關內容」），
        有講頁碼就用那頁的文字；用 Claude 時先請它看畫面挑關鍵詞；其他大腦用上一題的頁面文字。"""
        q = clean_query(text)
        if not is_weak_query(q):
            return q
        ctx = self.slide_context(page, region)
        if ctx:
            return f"{q} {ctx}".strip()
        if getattr(brain, "supports_web", False):     # 本機 Claude CLI／Claude API
            emit("status", "正在看畫面，決定要查什麼…")
            last_ctx = self.slide_context(self.last_slide, region)
            kw = self.ask_keywords(brain, text, region, last_ctx, shot, cancel,
                                   self.kb.folder_map(query=q, max_chars=1500))
            log.info("請模型挑的搜尋關鍵詞：%r", kw)
            if kw:
                return f"{q} {kw}".strip()
        ctx = self.slide_context(self.last_slide, region)
        return f"{q} {ctx}".strip()

    def ask_keywords(self, brain, text, region, ctx, shot, cancel, folder_map: str = "") -> str:
        got: list[str] = []
        req = BrainRequest(text, region.label if region else None, None, shot, self.deck,
                           prompt_override=keyword_prompt(text, region.label if region else None, ctx, bool(shot),
                                                          folder_map))
        try:
            brain.generate(req, lambda k, d: got.append(d) if k == "text" and isinstance(d, str) else None, cancel)
        except Exception:
            log.exception("挑關鍵詞失敗")
            return ""
        line = " ".join("".join(got).split())
        return line.lstrip("#-* ").strip()[:80]

    def folder_note(self, q: str, hits, ready: bool, folder_map: str = "", overview: bool = False) -> str:
        if overview and folder_map:
            n = len(self.kb.files)
            return f"看資料夾目錄（{n} 個檔）" + (f"，另外找到 {len(hits)} 段" if hits else "")
        if hits:
            return f"資料夾找到 {len(hits)} 段"
        if folder_map:
            return "關鍵字沒找到，改請大腦看資料夾目錄"
        if not self.kb.chunks:
            if not ready:
                return "資料夾還在建索引，這次沒查到；等控制條顯示「索引好了」再問一次"
            if any("套件" in x for x in self.kb.skipped):
                return "資料夾裡的檔讀不了：還沒裝讀 PDF／Word 的套件（雙擊 setup-again.bat）"
            return "資料夾裡沒有讀得到的檔（支援 pptx／pdf／docx／txt／md）"
        shown = q if len(q) <= 18 else q[:18] + "…"
        return f"資料夾裡沒找到「{shown}」相關內容" if q else "沒聽出要找什麼，請講出關鍵字再問一次"

    def _to_global(self, rect, g) -> QRect:
        x, y, w, h = rect
        return QRect(g.x() + x, g.y() + y, w, h)

    def on_brain_event(self, rid: int, kind: str, data):
        if rid != self.req_id or self.cancel.is_set():
            return
        c = self.cur
        g = c["screen"].geometry()
        if kind == "model":
            self.on_model_seen(str(data))
            return
        if kind == "status":
            self.overlay.set_note(str(data))
            self.bar.set_status(str(data))
            return
        if kind == "header":
            header = data if isinstance(data, dict) else None
            new = planner.refine_with_header(c["plan"], header, self.deck, c["region"], g.width(), g.height())
            area = planner.area_from_header(header, g.width(), g.height())
            if header and isinstance(header.get("slide"), int):
                self.last_slide = header["slide"]
            if area:   # 記住投影片在螢幕上的位置，下一題的灰框一開始就框對
                self.slide_area[(g.x(), g.y(), g.width(), g.height())] = area
            log.info("位置：模型框=%s 投影片範圍=%s → %s", header.get("box") if header else None, area,
                     new or "不移動")
            if new:
                c["plan"].rect = new
                self.overlay.move_to(self._to_global(new, g))
            c["t_header"] = time.perf_counter() - c["t0"]
        elif kind == "text":
            if not c["got_text"]:
                c["got_text"] = True
                c["t_first"] = time.perf_counter() - c["t0"]
                self.fuse.stop()
                from .geometry import expand_for_content
                big = expand_for_content(c["plan"].rect, g.width(), g.height(),
                                         self.s.min_box_width, self.s.min_box_height)
                self.overlay.append_text(data, self._to_global(big, g))
            else:
                self.overlay.append_text(data)
        elif kind == "done":
            self.fuse.stop()
            total = time.perf_counter() - c["t0"]
            log.info("完成 #%d：辨識 %.2f、第一個字 %.2f、全部 %.2f 秒", rid, c.get("t_stt", 0),
                     c.get("t_first", 0), total)
            if not c["got_text"]:
                self.overlay.show_error("模型沒有回任何內容，再試一次。")
            else:
                self.overlay.finish(self.s.auto_hide_seconds)
            self.bar.set_status(f"完成：全部 {total:.1f} 秒（說完到第一個字 {c.get('t_first', 0):.1f} 秒）")
        elif kind == "error":
            self.fuse.stop()
            log.warning("錯誤 #%d：%s", rid, data)
            self.overlay.show_error(str(data))
            self.bar.set_status(str(data))

    def _fuse_blown(self):
        if self.cur.get("got_text"):
            return
        self.cancel.set()
        msg = f"等了 {self.timeout_for_brain(self.cur.get('web', False))} 秒還沒有回應，先跳過。可以再按一次 F8 重講。"
        log.warning("逾時 #%d", self.req_id)
        self.overlay.show_error(msg)
        self.bar.set_status(msg)

    # ------------------------------------------------------------ 控制條
    def save_transparency(self, v: int):
        self.s.transparency = config.clamp_transparency(v)
        self.s.save()

    def save_bar_pos(self, x: int, y: int):
        self.s.control_bar_pos = [x, y]
        self.s.save()

    def test_box(self):
        """試框：先秀「正在補充中」，1.5 秒後換成示範內容，方便調透明度。"""
        self.cancel_current()
        scr = self.target_screen()
        g = scr.geometry()
        plan = planner.plan_pending(parse_region("右上角"), None, None, g.width(), g.height())
        self.overlay.show_pending(self._to_global(plan.rect, g), "（試框）右上角那塊幫我補充")
        self.req_id += 1
        rid = self.req_id
        self.cancel = threading.Event()
        self.cur = {"t0": time.perf_counter(), "plan": plan, "region": None, "screen": scr, "got_text": False}
        cancel = self.cancel
        threading.Thread(target=lambda: DemoBrain(delay=1.5).generate(
            BrainRequest("試框"), lambda k, d: self.bridge.brainEvent.emit(rid, k, d), cancel),
            daemon=True).start()

    def open_settings(self, tab: str = ""):
        from .audio import list_input_devices
        from .settings_dialog import SettingsDialog
        try:
            mics = list_input_devices()
        except Exception:
            mics = []
        screens = [f"{s.name()} {s.geometry().width()}×{s.geometry().height()}" for s in self.app.screens()]
        old = (self.s.stt_backend, self.s.stt_model, self.s.stt_device, self.s.hotwords, self.s.auto_hotwords,
               self.s.pptx_path, self.s.brain, self.s.cli_command, self.s.cli_model)
        old_kb = list(self.s.kb_folders)
        old_summary = (self.s.kb_summary_enabled, self.s.brain)
        dlg = SettingsDialog(self.s, screens, mics)
        if tab:
            dlg.select_tab(tab)
        if dlg.exec():
            self.s.sync_modes()
            self.modes.apply_settings()
            self.skills, self.skill_problems = skill_mod.load_skills(extra=self.s.skill_dirs)
            self.bar.set_bar_transparency(self.s.bar_transparency)
            self.bar.set_shot_state(self.s.send_screenshot, self._hotkey_label(self.s.hotkey_toggle_shot))
            if self.tray is not None:
                self._act_shot.setChecked(bool(self.s.send_screenshot))
                self._act_frame.setChecked(self.s.shot_frame != "off")
            self.apply_frame_mode()
            new = (self.s.stt_backend, self.s.stt_model, self.s.stt_device, self.s.hotwords, self.s.auto_hotwords,
                   self.s.pptx_path, self.s.brain, self.s.cli_command, self.s.cli_model)
            if old[:4] != new[:4]:
                self.load_stt()
            elif old[4] != new[4]:
                self.apply_deck_terms()
            if old[5:] != new[5:]:
                self.load_deck()
            if old_kb != list(self.s.kb_folders):
                self.index_kb()
            self.apply_rescan()
            if not self.s.kb_summary_enabled:
                self.stop_summary()
            elif old_summary != (self.s.kb_summary_enabled, self.s.brain) or old_kb != list(self.s.kb_folders):
                self.summary_skip_session = False
                self.summary_failed = ""
                if old_kb == list(self.s.kb_folders):
                    QTimer.singleShot(500, self.maybe_summarize)
            self.refresh_model_label(probe=True)
            self.bar.set_cu_enabled(self.s.cu_enabled)
            if self.tray is not None:
                self._act_cu.setChecked(bool(self.s.cu_enabled))
            self.meeting.panel.apply_share_setting()
            self.bar.set_status("設定已儲存（熱鍵改動要重開程式）")

    def quit(self):
        self.cu.stop("程式關閉")
        self.stop_summary()
        try:
            self.modes.shutdown()
        except Exception:
            pass
        try:
            self.meeting.stop_all()
            self.meeting.panel.hide_panel()
        except Exception:
            pass
        self.cancel_current()
        if self.tray is not None:
            self.tray.hide()
        if self.hotkeys:
            self.hotkeys.stop()
        self.app.quit()


def _setup_logging():
    path = config.APP_DIR / "voicecue.log"
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.FileHandler(path, encoding="utf-8")])


def main():
    _setup_logging()
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("講了就幫你")
    try:
        c = Controller(app)
        c.start()
    except Exception as e:
        log.exception("啟動失敗")
        QMessageBox.critical(None, "啟動失敗", str(e))
        return 1
    app._controller = c  # 保持參照
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
