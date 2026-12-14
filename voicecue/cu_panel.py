"""computer-use 模式的兩個小視窗。都不會被截圖拍到（不會干擾 Claude 看畫面）。

CuPlanPanel   可以點的面板：「正在想步驟」→「要這樣做嗎？[開始][取消]」→「做完了／停下了 [關閉]」
CuProgressPanel 動手時右上角的進度條：滑鼠點得穿（不擋 Claude 點下面的東西），
                停止請按 F9、控制條的「停止動手」或把滑鼠甩到螢幕左上角。
"""
from __future__ import annotations

import time

from PySide6.QtCore import QRect, Qt, QTimer, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout, QWidget

from . import winutil

PANEL_QSS = """
QWidget#cuPanel { background: rgba(28, 31, 36, 238); border: 1px solid #3a3f47; border-radius: 12px; }
QLabel { color: #e6edf3; font-size: 14px; }
QLabel#title { font-size: 17px; font-weight: 700; color: #ffffff; }
QLabel#summary { font-size: 14px; color: #c9d1d9; }
QLabel#steps { font-size: 14px; color: #e6edf3; }
QLabel#warn { font-size: 13px; color: #f2cc60; }
QLabel#note { font-size: 12px; color: #8b949e; }
QPushButton { color: #e6edf3; background: #30363d; border: 1px solid #484f58; border-radius: 6px;
              padding: 6px 18px; font-size: 14px; }
QPushButton:hover { background: #3b424b; }
QPushButton#start { background: #e8251a; border-color: #e8251a; color: white; font-weight: 700; }
QPushButton#start:hover { background: #ff3b30; }
"""


def _fmt_secs(s: float) -> str:
    s = int(max(0, s))
    return f"{s // 60}:{s % 60:02d}"


class CuPlanPanel(QWidget):
    accepted = Signal()
    rejected = Signal()
    closed = Signal()              # 結果面板按「關閉」
    reviseRequested = Signal()     # 按「補充修改」

    def __init__(self, font_family: str = "Microsoft JhengHei UI"):
        super().__init__(None)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFont(QFont(font_family, 10))
        self.mode = "hidden"
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.card = QWidget(self)
        self.card.setObjectName("cuPanel")
        self.card.setStyleSheet(PANEL_QSS)
        outer.addWidget(self.card)
        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(8)
        self.title = QLabel(); self.title.setObjectName("title")
        self.summary = QLabel(); self.summary.setObjectName("summary"); self.summary.setWordWrap(True)
        self.steps = QLabel(); self.steps.setObjectName("steps"); self.steps.setWordWrap(True)
        self.warn = QLabel(); self.warn.setObjectName("warn"); self.warn.setWordWrap(True)
        self.note = QLabel(); self.note.setObjectName("note"); self.note.setWordWrap(True)
        for w in (self.title, self.summary, self.steps, self.warn, self.note):
            lay.addWidget(w)
        row = QHBoxLayout()
        row.addStretch(1)
        self.btn_revise = QPushButton("補充修改")
        self.btn_revise.setToolTip("按了之後按住 F8，只說要改的地方，其他照原本的")
        self.btn_cancel = QPushButton("取消")
        self.btn_start = QPushButton("開始")
        self.btn_start.setObjectName("start")
        row.insertWidget(0, self.btn_revise)
        for b in (self.btn_cancel, self.btn_start):
            b.setFocusPolicy(Qt.NoFocus)
            row.addWidget(b)
        lay.addLayout(row)
        self.btn_start.clicked.connect(self._on_start)
        self.btn_cancel.clicked.connect(self._on_cancel)
        self.btn_revise.clicked.connect(self._on_revise)
        self.btn_revise.setFocusPolicy(Qt.NoFocus)
        self.setFixedWidth(460)
        self._top = QTimer(self)
        self._top.timeout.connect(lambda: winutil.keep_topmost(int(self.winId())))

    # ---- 狀態
    def _set(self, title, summary="", steps="", warn="", note="", start=None, cancel="取消"):
        self.title.setText(title)
        self.btn_revise.setText("補充修改")
        for w, t in ((self.summary, summary), (self.steps, steps), (self.warn, warn), (self.note, note)):
            w.setText(t)
            w.setVisible(bool(t))
        self.btn_start.setVisible(start is not None)
        self.btn_revise.setVisible(start is not None)
        if start:
            self.btn_start.setText(start)
        self.btn_cancel.setText(cancel)
        self._fit()

    def _fit(self) -> None:
        """自動換行的字要用「固定寬度下需要多高」來算，不然會被切掉。"""
        for w in (self.card, self.title, self.summary, self.steps, self.warn, self.note):
            w.ensurePolished()
        lay = self.layout()
        lay.invalidate(); lay.activate()
        h = lay.totalHeightForWidth(self.width()) if lay.hasHeightForWidth() else lay.totalSizeHint().height()
        self.setFixedHeight(max(h, lay.totalMinimumSize().height()))

    def show_planning(self, request: str, engine: str, screen_geo: QRect) -> None:
        self.mode = "planning"
        self._set("computer-use：正在看畫面、想步驟…", f"你說：「{request}」",
                  note=f"{engine}\n還沒有動你的電腦。想好之後會先列出步驟，你按「開始」才會動手。")
        self._place(screen_geo)

    def show_plan(self, plan, engine: str, excel_note: str, limits: str, screen_geo: QRect,
                  revised: bool = False) -> None:
        self.mode = "confirm"
        warn = "\n".join("⚠ " + w for w in plan.warnings)
        note = ("不滿意？按住 F8 只說要改的地方（例如「圖改成折線圖」），會照原本的要求加上補充重新列步驟。"
                "也可以直接說「開始」或「取消」。\n"
                f"{engine}\n{excel_note}\n{limits}\n"
                "做的時候按 F9、控制條的「停止動手」，或把滑鼠甩到螢幕左上角就會停。每一步都會截這個螢幕送給 Claude。")
        title = "computer-use：照你的補充改好了，要這樣做嗎？" if revised else "computer-use：要這樣做嗎？"
        self._set(title, plan.summary, plan.as_text(), warn, note, start="開始")
        self._place(screen_geo)

    def show_result(self, title: str, text: str, note: str, screen_geo: QRect) -> None:
        self.mode = "result"
        self._set(title, text, note=note, cancel="關閉")
        self._place(screen_geo)

    def _place(self, g: QRect) -> None:
        self._fit()
        x = g.x() + g.width() - self.width() - 32
        y = g.y() + max(32, (g.height() - self.height()) // 3)
        self.move(x, y)
        self.show()
        self.raise_()
        self._top.start(1500)

    def close_panel(self) -> None:
        self.mode = "hidden"
        self._top.stop()
        self.hide()

    def _on_start(self):
        if self.mode == "confirm":
            self.close_panel()
            self.accepted.emit()

    def _on_cancel(self):
        mode = self.mode
        self.close_panel()
        if mode in ("planning", "confirm"):
            self.rejected.emit()
        else:
            self.closed.emit()

    def _on_revise(self):
        if self.mode == "confirm":
            self.btn_revise.setText("按住 F8 說要改哪裡")
            self.reviseRequested.emit()

    def showEvent(self, e):  # noqa: N802
        super().showEvent(e)
        winutil.set_exclude_from_capture(int(self.winId()), True)
        winutil.force_topmost(int(self.winId()))


class CuProgressPanel(QWidget):
    """右上角的進度條（點得穿）。"""

    def __init__(self, font_family: str = "Microsoft JhengHei UI"):
        super().__init__(None)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                            | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setFont(QFont(font_family, 10))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = QWidget(self)
        card.setObjectName("cuPanel")
        card.setStyleSheet(PANEL_QSS + """
            QProgressBar { background: #30363d; border: none; border-radius: 4px; height: 8px; }
            QProgressBar::chunk { background: #e8251a; border-radius: 4px; }""")
        outer.addWidget(card)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(6)
        self.head = QLabel("computer-use 動手中"); self.head.setObjectName("title")
        self.step = QLabel(); self.step.setWordWrap(True)
        self.bar = QProgressBar(); self.bar.setTextVisible(False); self.bar.setFixedHeight(8)
        self.detail = QLabel(); self.detail.setObjectName("note")
        self.hint = QLabel("停止：F9／控制條「停止動手」／滑鼠甩到左上角"); self.hint.setObjectName("note")
        for w in (self.head, self.step, self.bar, self.detail, self.hint):
            lay.addWidget(w)
        self.setFixedWidth(360)
        self.started = time.monotonic()
        self.step_no, self.total, self.actions = 0, 0, 0
        self.step_text = "看畫面中…"
        self._tick = QTimer(self)
        self._tick.timeout.connect(self._refresh)
        self._top = QTimer(self)
        self._top.timeout.connect(lambda: winutil.keep_topmost(int(self.winId())))

    def start(self, total: int, screen_geo: QRect) -> None:
        self.started = time.monotonic()
        self.step_no, self.total, self.actions = 0, max(1, total), 0
        self.step_text = "看畫面中…"
        self.head.setText("computer-use 動手中")
        self._refresh()
        self.adjustSize()
        self.move(screen_geo.x() + screen_geo.width() - self.width() - 24, screen_geo.y() + 24)
        self.show()
        self._tick.start(500)
        self._top.start(1500)

    def set_progress(self, step: int, total: int, text: str) -> None:
        if total > 0:
            self.total = total
        self.step_no = max(0, min(step, self.total))
        self.step_text = text or self.step_text
        self._refresh()

    def set_action(self, n: int, name: str) -> None:
        self.actions = n
        self._refresh()

    def set_status(self, text: str) -> None:
        self.head.setText(text)

    def fraction(self) -> float:
        """進度條：做到第 k 步時顯示 (k-1)/n ~ k/n 之間，做完才 100%。"""
        if not self.total:
            return 0.0
        return max(0.0, (self.step_no - 0.5) / self.total) if self.step_no else 0.0

    def _refresh(self) -> None:
        self.bar.setMaximum(1000)
        self.bar.setValue(int(self.fraction() * 1000))
        label = f"步驟 {self.step_no}/{self.total}：{self.step_text}" if self.step_no else self.step_text
        self.step.setText(label)
        self.detail.setText(f"動作 {self.actions}　已經過 {_fmt_secs(time.monotonic() - self.started)}")

    def finish(self) -> None:
        self._tick.stop()
        self._top.stop()
        self.hide()

    def showEvent(self, e):  # noqa: N802
        super().showEvent(e)
        winutil.set_exclude_from_capture(int(self.winId()), True)
        winutil.force_topmost(int(self.winId()))
