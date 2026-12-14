"""截圖提示框：附上螢幕截圖打開時，在投影螢幕邊緣畫一圈細框，讓你知道截的是哪個螢幕。

點得穿、不搶焦點。Windows 上會設成「不被螢幕擷取拍到」，所以框本身不會出現在送給大腦的截圖裡
（實體投影機和觀眾還是看得到）。

顯示方式（設定 shot_frame）：
  talk   按住說話時顯示；剛打開截圖時閃 2 秒（預設）
  always 截圖打開時一直顯示
  off    不顯示
"""
from __future__ import annotations

from PySide6.QtCore import QRect, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

from . import winutil

FRAME_MODES = ("talk", "always", "off")
BORDER_PX = 4
COLOR = QColor(232, 37, 26, 200)


class ScreenFrame(QWidget):
    def __init__(self):
        super().__init__(None)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                            | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._flash = QTimer(self)
        self._flash.setSingleShot(True)
        self._flash.timeout.connect(self._flash_done)
        self._sticky = False      # always 模式時，閃完不收
        self._excluded = False

    def show_on(self, geometry: QRect) -> None:
        self.setGeometry(geometry)
        self.show()
        self.raise_()
        if not self._excluded:
            self._excluded = winutil.set_exclude_from_capture(int(self.winId()), True)
        winutil.force_topmost(int(self.winId()))

    def flash(self, geometry: QRect, ms: int = 2000) -> None:
        self.show_on(geometry)
        self._flash.start(ms)

    def set_sticky(self, on: bool) -> None:
        self._sticky = on

    def _flash_done(self) -> None:
        if not self._sticky:
            self.hide()

    def hide_now(self) -> None:
        self._flash.stop()
        self.hide()

    def paintEvent(self, _e):  # noqa: N802
        p = QPainter(self)
        pen = QPen(COLOR)
        pen.setWidth(BORDER_PX)
        pen.setJoinStyle(Qt.MiterJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        half = BORDER_PX // 2
        p.drawRect(self.rect().adjusted(half, half, -half - 1, -half - 1))
        p.end()
