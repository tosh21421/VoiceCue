"""自訂模式的執行（1.2.0）：開收音、切段、轉文字、問大腦、顯示在小窗或字幕範圍、存紀錄、排程。

內建的「簡報補充」還是走原本 app.py 的 F8 流程；這裡管其他所有模式。
"""
from __future__ import annotations

import logging
import queue
import threading
import time
from datetime import datetime

from PySide6.QtCore import QObject, QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QPushButton, QSizeGrip, QTextBrowser, QVBoxLayout,
                               QWidget)

from . import loopback, modes as M, winutil
from .config import APP_DIR

log = logging.getLogger("voicecue")

LOG_ROOT = APP_DIR / "logs"
MAX_QUEUE = 6          # 大腦來不及時，最多排幾段；再多就丟掉最舊的（翻譯晚太多反而沒用）


def _esc(t: str) -> str:
    return (t or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br>")


def open_capture(mode: M.Mode, on_level=None, keep_seconds: float = 120, source_factory=None):
    """依模式的收音來源開一個背景錄音（還沒 start）。"""
    if source_factory is not None:
        return loopback.LoopbackCapture(keep_seconds=keep_seconds, source_factory=source_factory,
                                        on_level=on_level, rate=getattr(source_factory, "rate", 48000))
    if mode.source == "speaker":
        return loopback.LoopbackCapture(mode.device, keep_seconds=keep_seconds, on_level=on_level)
    from .audio import MicSource, pick_rate
    rate = pick_rate(mode.device)
    return loopback.LoopbackCapture(keep_seconds=keep_seconds, rate=rate, on_level=on_level,
                                    source_factory=lambda: MicSource(mode.device, rate))


# ---------------------------------------------------------------- 小窗
PANEL_QSS = """
QWidget#modeCard { background: rgba(24, 26, 30, 236); border: 1px solid rgba(255,255,255,40); border-radius: 12px; }
QLabel { color: #e5e7eb; }
QLabel#title { font-size: 11pt; font-weight: 700; color: #ffffff; }
QLabel#status { color: #9ca3af; font-size: 9pt; }
QPushButton { background: rgba(255,255,255,20); color: #e5e7eb; border: 1px solid rgba(255,255,255,35);
              border-radius: 6px; padding: 3px 10px; }
QPushButton:hover { background: rgba(255,255,255,40); }
QPushButton#run[on="true"] { background: #E8251A; border: none; color: white; font-weight: 700; }
QPushButton#close { background: transparent; border: none; font-size: 11pt; padding: 0 4px; }
QTextBrowser { background: transparent; border: none; color: #f3f4f6; font-size: 10.5pt; }
"""


class ModePanel(QWidget):
    """一個模式一個小窗：最新的在最上面。研討會模式的問題會特別標出來。"""

    runToggled = Signal()
    clearRequested = Signal()
    closeRequested = Signal()
    openLogRequested = Signal()
    geometrySaved = Signal(list)

    def __init__(self, mode: M.Mode, font_family: str = "Microsoft JhengHei UI", geom: list | None = None,
                 hide_from_share: bool = True):
        super().__init__(None)
        self.mode = mode
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFont(QFont(font_family, 10))
        self.setWindowTitle(mode.name)
        self.hide_from_share = hide_from_share
        self.entries: list[str] = []       # HTML，最新的在前面
        self.count_q = 0
        self._drag: QPoint | None = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.card = QWidget(self)
        self.card.setObjectName("modeCard")
        self.card.setStyleSheet(PANEL_QSS)
        outer.addWidget(self.card)
        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(14, 10, 14, 8)
        lay.setSpacing(6)
        head = QHBoxLayout()
        self.title = QLabel(mode.name); self.title.setObjectName("title")
        self.title.setToolTip("拖這裡可以移動")
        self.btn_close = QPushButton("✕"); self.btn_close.setObjectName("close")
        head.addWidget(self.title, 1)
        head.addWidget(self.btn_close)
        lay.addLayout(head)
        row = QHBoxLayout()
        self.btn_run = QPushButton("● 聽"); self.btn_run.setObjectName("run")
        self.btn_clear = QPushButton("清空")
        self.btn_log = QPushButton("紀錄檔")
        self.btn_log.setToolTip("打開這個模式的紀錄資料夾")
        for b in (self.btn_run, self.btn_clear, self.btn_log, self.btn_close):
            b.setFocusPolicy(Qt.NoFocus)
        row.addWidget(self.btn_run)
        row.addStretch(1)
        row.addWidget(self.btn_clear)
        row.addWidget(self.btn_log)
        lay.addLayout(row)
        self.status = QLabel(""); self.status.setObjectName("status"); self.status.setWordWrap(True)
        lay.addWidget(self.status)
        self.list = QTextBrowser(); self.list.setOpenLinks(False)
        lay.addWidget(self.list, 1)
        grip = QHBoxLayout(); grip.addStretch(1); grip.addWidget(QSizeGrip(self.card))
        lay.addLayout(grip)
        self.btn_run.clicked.connect(self.runToggled.emit)
        self.btn_clear.clicked.connect(self.clearRequested.emit)
        self.btn_close.clicked.connect(self.closeRequested.emit)
        self.btn_log.clicked.connect(self.openLogRequested.emit)
        self.btn_log.setVisible(mode.save_log)
        self._top = QTimer(self)
        self._top.timeout.connect(lambda: winutil.keep_topmost(int(self.winId())))
        self.setMinimumSize(320, 240)
        if geom and len(geom) == 4:
            self.setGeometry(QRect(*[int(v) for v in geom]))
            self._placed = True
        else:
            self.resize(400, 460)
            self._placed = False
        self.set_running(False)
        self._render()

    # ---- 外觀
    def set_running(self, on: bool, device: str = "") -> None:
        self.btn_run.setProperty("on", "true" if on else "false")
        self.btn_run.setText("■ 停止" if on else "● 開始聽")
        self.btn_run.style().unpolish(self.btn_run); self.btn_run.style().polish(self.btn_run)

    def set_status(self, text: str) -> None:
        self.status.setText(text)

    def show_panel(self) -> None:
        if not self._placed:
            scr = self.screen().availableGeometry() if self.screen() else QRect(0, 0, 1280, 800)
            self.move(scr.right() - self.width() - 24, scr.top() + 80)
            self._placed = True
        self.show()
        self.raise_()
        winutil.set_exclude_from_capture(int(self.winId()), self.hide_from_share)
        self._top.start(2000)

    def hide_panel(self) -> None:
        self._top.stop()
        self.hide()

    # ---- 內容
    def add_heard(self, text: str, when: str) -> None:
        """只記逐字稿、或大腦還沒回來時先放原文。"""
        self.entries.insert(0, f"<p><span style='color:#9ca3af'>{when}</span>　{_esc(text)}</p>")
        self._render()

    def add_result(self, heard: str, result: str, when: str) -> None:
        self.entries.insert(0, f"<p><span style='color:#9ca3af'>{when}</span>　{_esc(result)}<br>"
                               f"<span style='color:#6b7280;font-size:9pt'>聽到：{_esc(heard)}</span></p>")
        self._render()

    def add_translation(self, heard: str, result: str, when: str) -> None:
        self.entries.insert(0, f"<p><span style='color:#9ca3af'>{when}</span>　<b>{_esc(result)}</b><br>"
                               f"<span style='color:#6b7280;font-size:9pt'>{_esc(heard)}</span></p>")
        self._render()

    def add_seminar(self, heard: str, info: dict, when: str) -> None:
        if info.get("is_question"):
            self.count_q += 1
            pts = "".join(f"<li>{_esc(p)}</li>" for p in info.get("points") or [])
            html = (f"<div style='background:#3b1d1b;border-left:4px solid #E8251A;padding:6px 8px;margin:4px 0'>"
                    f"<span style='color:#fca5a5;font-weight:700'>❓ 問題 {self.count_q}</span>"
                    f"<span style='color:#9ca3af'>　{when}</span><br>"
                    f"<b style='font-size:11.5pt'>{_esc(info.get('question'))}</b><br>"
                    + (f"<span style='color:#d1d5db'>摘要：{_esc(info.get('summary'))}</span><br>" if info.get("summary") else "")
                    + (f"<span style='color:#86efac'>可以回答的重點：</span><ul style='margin:2px 0 2px -18px'>{pts}</ul>" if pts else "")
                    + f"<span style='color:#6b7280;font-size:9pt'>聽到：{_esc(heard)}</span></div>")
        else:
            s = info.get("summary") or heard
            html = (f"<p><span style='color:#9ca3af'>{when}　發言</span>　{_esc(s)}</p>")
        self.entries.insert(0, html)
        self._render()

    def clear(self) -> None:
        self.entries.clear()
        self.count_q = 0
        self._render()

    def _render(self) -> None:
        if not self.entries:
            tip = {"translate": "開始聽之後，翻譯會一句一句出現在這裡。",
                   "seminar": "開始聽之後，台下的問題會整理成「問題／摘要／可以回答的重點」。"}.get(
                self.mode.action, "開始聽之後，結果會出現在這裡（新的在上面）。")
            self.list.setHtml(f"<p style='color:#9ca3af'>{tip}</p>")
            return
        self.list.setHtml("".join(self.entries[:200]))

    def text(self) -> str:
        return self.list.toPlainText()

    # ---- 拖動、記位置
    def mousePressEvent(self, e):  # noqa: N802
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):  # noqa: N802
        if self._drag is not None:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, e):  # noqa: N802
        if self._drag is not None:
            self._drag = None
            g = self.geometry()
            self.geometrySaved.emit([g.x(), g.y(), g.width(), g.height()])


# ---------------------------------------------------------------- 字幕
class SubtitleOverlay(QWidget):
    """疊在畫面上你選的範圍：點得穿、不搶焦點、最新的一句在最下面，像字幕一樣往上捲。"""

    def __init__(self, font_family: str = "Microsoft JhengHei UI", max_lines: int = 3, idle_hide_seconds: int = 20):
        super().__init__(None)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                            | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.font_family = font_family
        self.max_lines = max_lines
        self.lines: list[tuple[str, str]] = []    # (主要文字, 小字原文)
        self.tag = ""
        self._idle = QTimer(self)
        self._idle.setSingleShot(True)
        self._idle.timeout.connect(self._fade)
        self.idle_ms = idle_hide_seconds * 1000
        self._top = QTimer(self)
        self._top.timeout.connect(lambda: winutil.keep_topmost(int(self.winId())))

    def place(self, screen_geo: QRect, rect: list) -> None:
        x, y, w, h = rect
        self.setGeometry(QRect(screen_geo.x() + int(x * screen_geo.width()), screen_geo.y() + int(y * screen_geo.height()),
                               max(80, int(w * screen_geo.width())), max(40, int(h * screen_geo.height()))))

    def set_tag(self, tag: str) -> None:
        self.tag = tag
        self.update()

    def push(self, text: str, small: str = "") -> None:
        self.lines.append((text.strip(), small.strip()))
        self.lines = self.lines[-self.max_lines:]
        if not self.isVisible():
            self.show()
            self._top.start(2000)
        self.update()
        if self.idle_ms > 0:
            self._idle.start(self.idle_ms)

    def _fade(self) -> None:
        self.lines.clear()
        self.update()

    def hide_now(self) -> None:
        self._idle.stop()
        self._top.stop()
        self.lines.clear()
        self.hide()

    def paintEvent(self, _e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.rect().adjusted(1, 1, -1, -1)
        if self.tag or self.lines:
            p.setBrush(QColor(0, 0, 0, 175))
            p.setPen(QPen(QColor(255, 255, 255, 40), 1))
            p.drawRoundedRect(r, 10, 10)
        pad = 12
        top = r.top() + pad
        if self.tag:
            f = QFont(self.font_family); f.setPixelSize(13)
            p.setFont(f)
            p.setPen(QColor(252, 165, 165))
            p.drawText(QRect(r.left() + pad, top, r.width() - 2 * pad, 18), Qt.AlignLeft | Qt.AlignVCenter, self.tag)
            top += 20
        if not self.lines:
            return
        avail = r.bottom() - pad - top
        width = r.width() - 2 * pad

        def layout(big: int):
            small = max(10, int(big * 0.5))
            fb = QFont(self.font_family); fb.setPixelSize(big); fb.setBold(True)
            fs = QFont(self.font_family); fs.setPixelSize(small)
            out = []
            for i, (text, sm) in enumerate(self.lines):
                hb = QFontMetrics(fb).boundingRect(QRect(0, 0, width, 10000), Qt.TextWordWrap, text).height()
                hs = QFontMetrics(fs).boundingRect(QRect(0, 0, width, 10000), Qt.TextWordWrap, sm).height() if sm else 0
                out.append((text, sm, hb, hs, i == len(self.lines) - 1))
            return fb, fs, out

        # 字的大小跟著框高調整；放不下就縮小字，再放不下就先丟掉最舊的句子
        per = max(28, avail // max(1, len(self.lines)))
        big = max(14, min(40, int(per * 0.5)))
        fb, fs, blocks = layout(big)
        while big > 14 and sum(b[2] + b[3] + 6 for b in blocks) > avail:
            big -= 2
            fb, fs, blocks = layout(big)
        while len(blocks) > 1 and sum(b[2] + b[3] + 6 for b in blocks) > avail:
            blocks.pop(0)
        total = sum(b[2] + b[3] + 6 for b in blocks)
        y = max(top, r.bottom() - pad - total + 6)     # 貼著底部排
        p.setClipRect(r.adjusted(pad // 2, 0, -pad // 2, -pad // 2))
        for text, sm, hb, hs, newest in blocks:
            p.setFont(fb)
            p.setPen(QColor(255, 255, 255) if newest else QColor(209, 213, 219))
            p.drawText(QRect(r.left() + pad, y, width, hb), Qt.TextWordWrap, text)
            y += hb
            if sm:
                p.setFont(fs)
                p.setPen(QColor(156, 163, 175))
                p.drawText(QRect(r.left() + pad, y, width, hs), Qt.TextWordWrap, sm)
                y += hs
            y += 6


# ---------------------------------------------------------------- 選範圍
class RegionPicker(QWidget):
    """蓋住整個螢幕，用滑鼠拖一個框；放開就決定，Esc 取消。回傳 0～1 的比例。"""

    picked = Signal(list)
    cancelled = Signal()

    def __init__(self, screen_geo: QRect, initial: list | None = None):
        super().__init__(None)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setGeometry(screen_geo)
        self.setCursor(Qt.CrossCursor)
        self._a: QPoint | None = None
        self._b: QPoint | None = None
        if initial and len(initial) == 4:
            x, y, w, h = initial
            self._a = QPoint(int(x * screen_geo.width()), int(y * screen_geo.height()))
            self._b = QPoint(int((x + w) * screen_geo.width()), int((y + h) * screen_geo.height()))

    def current(self) -> list | None:
        if self._a is None or self._b is None:
            return None
        r = QRect(self._a, self._b).normalized()
        W, H = max(1, self.width()), max(1, self.height())
        if r.width() < 20 or r.height() < 20:
            return None
        return [round(r.x() / W, 4), round(r.y() / H, 4), round(r.width() / W, 4), round(r.height() / H, 4)]

    def mousePressEvent(self, e):  # noqa: N802
        self._a = self._b = e.position().toPoint()
        self.update()

    def mouseMoveEvent(self, e):  # noqa: N802
        if self._a is not None:
            self._b = e.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, e):  # noqa: N802
        self._b = e.position().toPoint()
        r = self.current()
        if r:
            self.picked.emit(r)
            self.close()
        else:
            self.update()

    def keyPressEvent(self, e):  # noqa: N802
        if e.key() == Qt.Key_Escape:
            self.cancelled.emit()
            self.close()
        elif e.key() in (Qt.Key_Return, Qt.Key_Enter) and self.current():
            self.picked.emit(self.current())
            self.close()

    def paintEvent(self, _e):  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(0, 0, 0, 110))
        f = QFont(); f.setPixelSize(22); f.setBold(True)
        p.setFont(f)
        p.setPen(QColor(255, 255, 255))
        p.drawText(self.rect().adjusted(0, 40, 0, 0), Qt.AlignHCenter | Qt.AlignTop,
                   "用滑鼠拖一個框，放開就決定字幕的位置（Esc 取消）")
        if self._a is not None and self._b is not None:
            r = QRect(self._a, self._b).normalized()
            p.setCompositionMode(QPainter.CompositionMode_Clear)
            p.fillRect(r, Qt.transparent)
            p.setCompositionMode(QPainter.CompositionMode_SourceOver)
            p.fillRect(r, QColor(232, 37, 26, 40))
            p.setPen(QPen(QColor(232, 37, 26), 3))
            p.drawRect(r)


def pick_region(screen_geo: QRect, initial: list | None = None) -> list | None:
    """開選範圍的畫面，等使用者拖完（或 Esc）才回來。"""
    from PySide6.QtCore import QEventLoop
    w = RegionPicker(screen_geo, initial)
    box: dict = {}
    loop = QEventLoop()
    w.picked.connect(lambda r: (box.__setitem__("r", r), loop.quit()))
    w.cancelled.connect(loop.quit)
    w.destroyed.connect(loop.quit)
    w.setAttribute(Qt.WA_DeleteOnClose, True)
    w.show(); w.raise_(); w.activateWindow()
    loop.exec()
    return box.get("r")


# ---------------------------------------------------------------- 執行一個模式
class ModeRun:
    """一個正在執行的模式：一條錄音、一個切段器、一條排隊處理的執行緒。"""

    def __init__(self, ctl: "ModeController", mode: M.Mode, by_schedule: bool = False):
        self.ctl = ctl
        self.mode = mode
        self.by_schedule = by_schedule
        self.cap: loopback.LoopbackCapture | None = None
        self.seg = M.Segmenter(mode.quiet_seconds, mode.max_segment_seconds) if mode.continuous else None
        self.q: queue.Queue = queue.Queue()
        self.stop_ev = threading.Event()
        self.worker: threading.Thread | None = None
        self.context: list[str] = []
        self.dropped = 0
        self.started_at = time.monotonic()
        self.log = M.ModeLog(ctl.log_root, mode.name) if mode.save_log else None

    def _level(self, v: float) -> None:
        if self.seg is None or self.cap is None:
            return
        cut = self.seg.feed(v)
        if cut:
            self._enqueue(cut)

    def _enqueue(self, cut) -> None:
        cap = self.cap
        if cap is None:
            return
        a, b = int(cut[0] * cap.rate), int(cut[1] * cap.rate)
        audio = cap.read_range(a, b)
        if audio.size < 16000 * 0.3:
            return
        while self.q.qsize() >= MAX_QUEUE:
            try:
                self.q.get_nowait()
                self.dropped += 1
            except queue.Empty:
                break
        self.q.put((audio, datetime.now()))

    def start(self) -> str:
        self.cap = self.ctl.make_capture(self.mode, self._level if self.seg else None)
        self.cap.start()
        self.worker = threading.Thread(target=self._work, name=f"mode-{self.mode.id}", daemon=True)
        self.worker.start()
        return self.cap.device or ""

    def stop(self, process_rest: bool = True) -> None:
        cap, self.cap = self.cap, None
        if cap is None:
            self.stop_ev.set()
            return
        if self.mode.continuous:
            if process_rest and self.seg is not None:
                tail = self.seg.flush()
                self.cap = cap
                if tail:
                    self._enqueue(tail)
                self.cap = None
            cap.stop()
        else:
            audio = cap.stop()       # 按住型：整段一起處理
            if process_rest and audio.size >= 16000 * 0.4 and not loopback.is_silent(audio):
                self.q.put((audio, datetime.now()))
        self.q.put(None)            # 處理完排隊的就結束

    def _work(self) -> None:
        while True:
            item = self.q.get()
            if item is None:
                break
            audio, when = item
            try:
                self.ctl.process(self, audio, when)
            except Exception as e:  # noqa: BLE001
                log.exception("模式「%s」處理失敗", self.mode.name)
                self.ctl.statusFor.emit(self.mode.id, f"這段處理失敗：{e}")


# ---------------------------------------------------------------- 控制
class ModeController(QObject):
    """ctl 是主程式（App）：用它的語音辨識、大腦、設定、簡報、控制條。"""

    heard = Signal(str, str, str)          # (模式 id, 時間, 原文)
    result = Signal(str, str, str, object) # (模式 id, 時間, 原文, 結果：字串或 dict)
    statusFor = Signal(str, str)           # (模式 id, 訊息)
    runningChanged = Signal(list)          # 正在執行的模式名稱

    def __init__(self, ctl, capture_factory=None, panel_factory=None, subtitle_factory=None):
        super().__init__()
        self.ctl = ctl
        self.capture_factory = capture_factory
        self.panel_factory = panel_factory or ModePanel
        self.subtitle_factory = subtitle_factory or SubtitleOverlay
        self.log_root = LOG_ROOT
        self.runs: dict[str, ModeRun] = {}
        self.panels: dict[str, ModePanel] = {}
        self.subtitles: dict[str, SubtitleOverlay] = {}
        self.manual_off: set[str] = set()     # 排程時間內被手動關掉的（這段時間不再自動開）
        self.heard.connect(self._on_heard)
        self.result.connect(self._on_result)
        self.statusFor.connect(self._on_status)
        self.sched = QTimer(self)
        self.sched.timeout.connect(self.check_schedule)
        self.sched.start(20_000)

    @property
    def s(self):
        return self.ctl.s

    def modes(self) -> list[M.Mode]:
        return M.normalize(getattr(self.s, "modes", []), self.s)

    def get(self, mode_id: str) -> M.Mode | None:
        return next((m for m in self.modes() if m.id == mode_id), None)

    def running(self, mode_id: str) -> bool:
        return mode_id in self.runs

    def make_capture(self, mode: M.Mode, on_level):
        if self.capture_factory is not None:
            return self.capture_factory(mode, on_level)
        return open_capture(mode, on_level)

    # ---- 開關
    def hotkey_bindings(self) -> tuple[dict, list]:
        """給 app 的熱鍵：{動作名稱: 熱鍵}、按住型的動作名稱。內建簡報補充不在這裡（它是 talk）。"""
        binds, holds = {}, []
        for m in self.modes():
            if m.builtin == "cue" or not m.enabled or not m.hotkey:
                continue
            name = "mode:" + m.id
            binds[name] = m.hotkey
            if m.trigger == "hold":
                holds.append(name)
        return binds, holds

    def on_action(self, name: str) -> bool:
        """熱鍵送來的動作；是模式的就處理並回傳 True。"""
        if not name.startswith("mode:"):
            return False
        body = name[5:]
        if body.endswith("_down"):
            self.start(body[:-5])
        elif body.endswith("_up"):
            self.stop(body[:-3])
        else:
            self.toggle(body)
        return True

    def toggle(self, mode_id: str) -> None:
        if self.running(mode_id):
            self.stop(mode_id, manual=True)
        else:
            self.start(mode_id)

    def start(self, mode_id: str, by_schedule: bool = False) -> bool:
        m = self.get(mode_id)
        if m is None or m.builtin == "cue" or self.running(mode_id):
            return False
        if not m.enabled:
            self.ctl.bar.set_status(f"模式「{m.name}」關著（⚙ → 模式 打勾才能用）")
            return False
        if not by_schedule:
            self.manual_off.discard(mode_id)
        run = ModeRun(self, m, by_schedule)
        try:
            dev = run.start()
        except Exception as e:  # noqa: BLE001
            msg = str(e) or e.__class__.__name__
            log.exception("模式「%s」開始失敗", m.name)
            self.ctl.bar.set_status(f"「{m.name}」開不起來：{msg}")
            self._ensure_output(m)
            self._on_status(mode_id, f"開不起來：{msg}")
            return False
        self.runs[mode_id] = run
        out = self._ensure_output(m)
        src = ("電腦聲音" if m.source == "speaker" else "麥克風") + f"：{dev or '預設'}"
        how = "按住中…放開就處理" if m.trigger == "hold" else "一直聽，停頓就處理一句"
        self._on_status(mode_id, f"{'排程自動開始，' if by_schedule else ''}{how}（{src}）")
        if isinstance(out, ModePanel):
            out.set_running(True)
        self.ctl.bar.set_status(f"「{m.name}」開始聽（{src}）")
        log.info("模式開始：%s（%s，%s，%s）", m.name, m.action, src, m.trigger)
        self._emit_running()
        return True

    def stop(self, mode_id: str, manual: bool = False) -> None:
        run = self.runs.pop(mode_id, None)
        if run is None:
            return
        if manual and run.mode.trigger == "schedule" and (run.by_schedule or M.in_schedule(run.mode)):
            self.manual_off.add(mode_id)
        run.stop()
        p = self.panels.get(mode_id)
        if p is not None:
            p.set_running(False)
        if run.mode.trigger == "hold":
            self._on_status(mode_id, "處理中…")
        else:
            self._on_status(mode_id, "已停止")
            sub = self.subtitles.get(mode_id)
            if sub is not None:
                sub.set_tag("")
        self.ctl.bar.set_status(f"「{run.mode.name}」{'處理中…' if run.mode.trigger == 'hold' else '停止'}")
        log.info("模式停止：%s", run.mode.name)
        self._emit_running()

    def stop_all(self) -> None:
        for mid in list(self.runs):
            self.stop(mid)

    def close_outputs(self, mode_id: str) -> None:
        self.stop(mode_id, manual=True)
        p = self.panels.pop(mode_id, None)
        if p is not None:
            p.hide_panel()
            p.deleteLater()
        s = self.subtitles.pop(mode_id, None)
        if s is not None:
            s.hide_now()
            s.deleteLater()

    def shutdown(self) -> None:
        self.sched.stop()
        for mid in list(self.runs):
            run = self.runs.pop(mid)
            run.stop(process_rest=False)
        for p in self.panels.values():
            p.hide_panel()
        for s in self.subtitles.values():
            s.hide_now()

    def _emit_running(self) -> None:
        names = [r.mode.name for r in self.runs.values()]
        self.runningChanged.emit(names)
        bar = self.ctl.bar
        if hasattr(bar, "set_modes_running"):
            bar.set_modes_running(names)

    def apply_settings(self) -> None:
        """設定改了：關掉被刪掉或停用的模式；正在跑的模式換成新設定要重新開才生效。"""
        current = {m.id: m for m in self.modes()}
        for mid in list(self.runs):
            m = current.get(mid)
            if m is None or not m.enabled:
                self.close_outputs(mid)
        for mid in list(self.panels):
            if mid not in current:
                self.close_outputs(mid)
        self.check_schedule()

    # ---- 排程
    def check_schedule(self, now: datetime | None = None) -> None:
        for m in self.modes():
            if m.trigger != "schedule" or m.builtin == "cue":
                continue
            want = M.in_schedule(m, now)
            if not want:
                self.manual_off.discard(m.id)
                run = self.runs.get(m.id)
                if run is not None and run.by_schedule:
                    self.stop(m.id)
                    self._on_status(m.id, f"排定時間到了（{m.end_time}），自動停止")
            elif m.id not in self.runs and m.id not in self.manual_off:
                self.start(m.id, by_schedule=True)

    # ---- 輸出
    def _screen_geo(self, idx: int) -> QRect:
        from PySide6.QtWidgets import QApplication
        screens = QApplication.screens()
        if not screens:
            return QRect(0, 0, 1920, 1080)
        if idx is None or idx < 0:
            try:
                return self.ctl.target_screen().geometry()
            except Exception:
                idx = 0
        return screens[min(idx, len(screens) - 1)].geometry()

    def _ensure_output(self, m: M.Mode):
        if m.output == "subtitle" and m.action != "seminar":
            sub = self.subtitles.get(m.id)
            if sub is None:
                sub = self.subtitle_factory(self.s.font_family, m.subtitle_lines)
                self.subtitles[m.id] = sub
            sub.max_lines = m.subtitle_lines
            sub.place(self._screen_geo(m.subtitle_screen), m.subtitle_rect)
            sub.set_tag(f"● {m.name}")
            sub.show()
            return sub
        p = self.panels.get(m.id)
        if p is None:
            geom = (getattr(self.s, "mode_panel_geom", {}) or {}).get(m.id)
            p = self.panel_factory(m, self.s.font_family, geom, bool(getattr(self.s, "mode_hide_from_share", True)))
            p.runToggled.connect(lambda mid=m.id: self.toggle(mid))
            p.clearRequested.connect(lambda mid=m.id: self.panels[mid].clear() if mid in self.panels else None)
            p.closeRequested.connect(lambda mid=m.id: self.close_outputs(mid))
            p.openLogRequested.connect(lambda mid=m.id: self.open_log(mid))
            p.geometrySaved.connect(lambda g, mid=m.id: self._save_geom(mid, g))
            self.panels[m.id] = p
        p.mode = m
        p.title.setText(m.name)
        p.btn_log.setVisible(m.save_log)
        p.show_panel()
        return p

    def show_panel(self, mode_id: str) -> None:
        m = self.get(mode_id)
        if m is not None:
            self._ensure_output(m)

    def _save_geom(self, mode_id: str, g: list) -> None:
        d = dict(getattr(self.s, "mode_panel_geom", {}) or {})
        d[mode_id] = g
        self.s.mode_panel_geom = d
        try:
            self.s.save()
        except Exception:
            pass

    def open_log(self, mode_id: str) -> None:
        m = self.get(mode_id)
        if m is None:
            return
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        d = self.log_root / M.safe_name(m.name)
        d.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))

    # ---- 處理（在背景執行緒）
    def transcribe(self, mode: M.Mode, audio) -> str:
        stt = self.ctl.stt
        if stt is None or not self.ctl.stt_ready:
            raise RuntimeError("語音模型還在載入，請稍等")
        try:
            return stt.transcribe(audio, language=mode.stt_lang)
        except TypeError:          # 舊的或測試用的語音辨識沒有 language
            return stt.transcribe(audio)

    def deck_hint(self) -> str:
        deck = getattr(self.ctl, "deck", None)
        try:
            return deck.text_for_prompt(1500) if deck is not None else ""
        except Exception:
            return ""

    def process(self, run: ModeRun, audio, when: datetime) -> None:
        from .meeting import ask_brain
        m = run.mode
        t0 = time.perf_counter()
        text = self.transcribe(m, audio)
        if not text.strip():
            return
        ts = when.strftime("%H:%M:%S")
        ctx = " ".join(run.context)[-600:]
        deck = self.deck_hint() if m.action == "seminar" else ""
        prompt = M.build_prompt(m, text, ctx, deck)
        run.context.append(text.strip())
        run.context[:] = run.context[-8:]
        if prompt is None:
            self.heard.emit(m.id, ts, text)
            if run.log:
                run.log.write(text, when=when)
            return
        brain = self.ctl.make_brain(brain=m.brain or None)
        reply = ask_brain(brain, prompt, None, threading.Event())
        if m.action == "seminar":
            info = M.parse_seminar(reply)
            self.result.emit(m.id, ts, text, info)
            if run.log:
                body = []
                if info["is_question"]:
                    body.append(f"**問題**：{info['question']}")
                if info["summary"]:
                    body.append(f"**摘要**：{info['summary']}")
                body += [f"- {p}" for p in info["points"]]
                run.log.write(text, "\n".join(body), when=when, title="問題" if info["is_question"] else "發言")
        else:
            out = M.clean_translation(reply) if m.action == "translate" else reply.strip()
            self.result.emit(m.id, ts, text, out)
            if run.log:
                run.log.write(text, out, when=when)
        extra = f"（大腦太慢，丟掉了 {run.dropped} 段）" if run.dropped else ""
        log.info("模式「%s」：%.1f 秒聲音 → %d 字 → %.1f 秒%s", m.name, audio.size / 16000, len(text),
                 time.perf_counter() - t0, extra)

    # ---- 畫面執行緒
    def _on_heard(self, mode_id: str, ts: str, text: str) -> None:
        m = self.get(mode_id)
        if m is None:
            return
        sub = self.subtitles.get(mode_id)
        if sub is not None and m.output == "subtitle":
            sub.push(text)
        p = self.panels.get(mode_id)
        if p is not None:
            p.add_heard(text, ts)
        if m.trigger == "hold":
            self._on_status(mode_id, "好了")

    def _on_result(self, mode_id: str, ts: str, heard: str, res) -> None:
        m = self.get(mode_id)
        if m is None:
            return
        if m.action == "seminar":
            p = self.panels.get(mode_id) or self._ensure_output(m)
            p.add_seminar(heard, res, ts)
            if res.get("is_question"):
                self.ctl.bar.set_status(f"❓ {res.get('question', '')[:40]}")
            return
        sub = self.subtitles.get(mode_id)
        if sub is not None and m.output == "subtitle":
            sub.push(res, heard if m.action == "translate" else "")
        p = self.panels.get(mode_id)
        if p is not None:
            if m.action == "translate":
                p.add_translation(heard, res, ts)
            else:
                p.add_result(heard, res, ts)
        if m.trigger == "hold" and mode_id not in self.runs:
            self._on_status(mode_id, "好了")

    def _on_status(self, mode_id: str, text: str) -> None:
        p = self.panels.get(mode_id)
        if p is not None:
            p.set_status(text)
        sub = self.subtitles.get(mode_id)
        if sub is not None and not p:
            if text.startswith("開不起來") or "失敗" in text:
                sub.push("⚠ " + text)
