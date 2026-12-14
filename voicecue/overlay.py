"""疊在簡報上的補充框：灰色半透明、滑鼠點得穿、不搶焦點、永遠在最上層。

兩種狀態：
- pending：灰框框住你說的位置，中間寫「正在補充中…」
- content：補充內容直接換進同一個框（框太小會自動撐大）
"""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QWidget

from .config import clamp_transparency, transparency_to_alpha
from . import winutil

GRAY = (128, 136, 144)
ACCENT = QColor(232, 37, 26)
PAD = 16


def parse_blocks(text: str) -> list[tuple[str, str]]:
    """把模型的回覆拆成 (種類, 文字)：title / bullet / para。"""
    out: list[tuple[str, str]] = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            out.append(("title", line.lstrip("#").strip()))
        elif line[:1] in "-•*‧·" or line[:2] in ("- ", "• "):
            out.append(("bullet", line[1:].strip()))
        else:
            out.append(("para", line))
    return out


class OverlayBox(QWidget):
    stateChanged = Signal(bool, bool)   # (框有沒有在畫面上, 有沒有留住)：給控制條更新按鈕

    def __init__(self, font_family: str = "Microsoft JhengHei UI", transparency: int = 60):
        super().__init__(None)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                            | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus
                            | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.font_family = font_family
        self.transparency = clamp_transparency(transparency)
        self.mode = "hidden"
        self.transcript = ""
        self.body = ""
        self.message = ""
        self.note = ""                  # 「正在查資料夾…」「正在上網搜尋…」這類進度
        self.pinned = False
        self._dots = 0
        self._dot_timer = QTimer(self)
        self._dot_timer.timeout.connect(self._tick)
        self._top_timer = QTimer(self)
        self._top_timer.timeout.connect(lambda: winutil.keep_topmost(int(self.winId())))
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.fade_out)
        self._anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._anim.setEasingCurve(QEasingCurve.InOutQuad)
        self._anim.finished.connect(self._anim_done)

    # ---------- 外觀
    def set_transparency(self, value: int) -> None:
        self.transparency = clamp_transparency(value)
        self.update()

    def background_alpha(self) -> int:
        return transparency_to_alpha(self.transparency)

    # ---------- 狀態切換
    def show_pending(self, rect: QRect, transcript: str = "") -> None:
        self._hide_timer.stop()
        self._anim.stop()
        self.mode = "pending"
        self.pinned = False             # 新的一題從「沒留住」開始
        self.transcript = transcript
        self.body = ""
        self.message = ""
        self.note = ""
        self.setGeometry(rect)
        self.setWindowOpacity(1.0)
        self._dots = 0
        self._dot_timer.start(400)
        self._show()

    def set_note(self, text: str) -> None:
        """在「正在補充中」下面顯示一行進度。"""
        self.note = text or ""
        self.update()

    def move_to(self, rect: QRect) -> None:
        if self.mode != "hidden":
            self.setGeometry(rect)
            self.update()

    def append_text(self, chunk: str, content_rect: QRect | None = None) -> None:
        if self.mode != "content":
            self.mode = "content"
            self._dot_timer.stop()
            if content_rect is not None:
                self.setGeometry(content_rect)
        self.body += chunk
        self.update()

    def show_error(self, message: str, rect: QRect | None = None, hide_after_ms: int = 8000) -> None:
        self._dot_timer.stop()
        self.mode = "error"
        self.message = message
        if rect is not None:
            self.setGeometry(rect)
        self.setWindowOpacity(1.0)
        self._show()
        self._hide_timer.start(hide_after_ms)
        self.update()

    def finish(self, auto_hide_seconds: int) -> None:
        if auto_hide_seconds > 0 and not self.pinned:
            self._hide_timer.start(auto_hide_seconds * 1000)

    def toggle_pin(self) -> bool:
        self.pinned = not self.pinned
        if self.pinned:
            self._hide_timer.stop()
            if self._anim.state() == QPropertyAnimation.Running:   # 正在淡出時按留住：救回來
                self._anim.stop()
                self.setWindowOpacity(1.0)
        self.update()
        self._emit_state()
        return self.pinned

    def _emit_state(self) -> None:
        self.stateChanged.emit(self.mode != "hidden", self.pinned)

    def hide_now(self) -> None:
        self._hide_timer.stop()
        self._dot_timer.stop()
        self._top_timer.stop()
        self._anim.stop()
        self.mode = "hidden"
        self.pinned = False
        self.hide()
        self._emit_state()

    def fade_out(self) -> None:
        if self.mode == "hidden":
            return
        self._anim.stop()
        self._anim.setDuration(600)
        self._anim.setStartValue(self.windowOpacity())
        self._anim.setEndValue(0.0)
        self._anim.start()

    def _anim_done(self) -> None:
        if self._anim.endValue() == 0.0:
            self.hide_now()

    def _show(self) -> None:
        self.show()
        self.raise_()
        winutil.force_topmost(int(self.winId()))
        self._top_timer.start(1500)
        self._emit_state()

    def _tick(self) -> None:
        self._dots = (self._dots + 1) % 4
        self.update()

    # ---------- 繪圖
    def _font(self, px: int, bold: bool = False) -> QFont:
        f = QFont(self.font_family)
        f.setPixelSize(max(9, px))
        f.setBold(bold)
        return f

    def _shadow_text(self, p: QPainter, rect: QRect, flags, text: str, color=QColor(255, 255, 255)) -> None:
        p.setPen(QColor(0, 0, 0, 230))
        for dx, dy in ((2, 0), (-2, 0), (0, 2), (0, -2), (1, 1), (-1, 1), (1, -1), (-1, -1), (2, 2)):
            p.drawText(rect.translated(dx, dy), flags, text)
        p.setPen(color)
        p.drawText(rect, flags, text)

    def layout_blocks(self, width: int, height: int, blocks: list[tuple[str, str]]):
        """找出能塞進框裡的最大字級。回傳 (字級, [(種類, 文字, 高度)])。"""
        for size in range(30, 10, -1):
            total, items = 0, []
            for kind, text in blocks:
                f = self._font(int(size * 1.25) if kind == "title" else size, kind == "title")
                fm = QFontMetrics(f)
                shown = ("• " + text) if kind == "bullet" else text
                br = fm.boundingRect(QRect(0, 0, width, 10000), Qt.TextWordWrap, shown)
                h = br.height() + int(size * 0.45)
                items.append((kind, shown, h))
                total += h
            if total <= height:
                return size, items
        return 11, items

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.rect().adjusted(2, 2, -2, -2)
        bg = QColor(*GRAY, self.background_alpha())
        if self.mode == "content":
            bg = QColor(36, 40, 46, self.background_alpha())
        p.setBrush(bg)
        p.setPen(QPen(ACCENT, 2.4))
        p.drawRoundedRect(r, 10, 10)
        inner = r.adjusted(PAD, PAD, -PAD, -PAD)
        small = max(12, min(18, inner.height() // 9))
        y = inner.top()
        if self.transcript and self.mode in ("pending", "content"):
            p.setFont(self._font(small))
            fm = QFontMetrics(p.font())
            line = fm.elidedText(f"你說的是：{self.transcript}", Qt.ElideRight, inner.width())
            self._shadow_text(p, QRect(inner.left(), y, inner.width(), fm.height()), Qt.AlignLeft, line,
                              QColor(230, 230, 230))
            y += fm.height() + 6
        if self.pinned:
            p.setFont(self._font(small, True))
            self._shadow_text(p, QRect(inner.left(), inner.top(), inner.width(), small + 6),
                              Qt.AlignRight, "📌 已留住")
        area = QRect(inner.left(), y, inner.width(), inner.bottom() - y)
        if self.mode == "pending":
            size = max(16, min(40, min(area.width() // 9, area.height() // 3)))
            p.setFont(self._font(size, True))
            if self.note:
                fm = QFontMetrics(p.font())
                main = QRect(area.left(), area.center().y() - fm.height(), area.width(), fm.height())
                self._shadow_text(p, main, Qt.AlignCenter, "正在補充中" + "." * self._dots)
                p.setFont(self._font(max(12, size // 2)))
                fm2 = QFontMetrics(p.font())
                line = fm2.elidedText(self.note, Qt.ElideRight, area.width())
                self._shadow_text(p, QRect(area.left(), main.bottom() + 6, area.width(), fm2.height()),
                                  Qt.AlignCenter, line, QColor(230, 230, 230))
            else:
                self._shadow_text(p, area, Qt.AlignCenter, "正在補充中" + "." * self._dots)
        elif self.mode == "error":
            p.setFont(self._font(max(14, min(24, area.height() // 5)), True))
            self._shadow_text(p, area, Qt.AlignCenter | Qt.TextWordWrap, self.message, QColor(255, 220, 210))
        elif self.mode == "content":
            blocks = parse_blocks(self.body)
            size, items = self.layout_blocks(area.width(), area.height(), blocks)
            yy = area.top()
            for kind, shown, h in items:
                p.setFont(self._font(int(size * 1.25) if kind == "title" else size, kind == "title"))
                color = QColor(255, 236, 120) if kind == "title" else QColor(255, 255, 255)
                self._shadow_text(p, QRect(area.left(), yy, area.width(), h), Qt.TextWordWrap, shown, color)
                yy += h
                if yy > area.bottom():
                    break
        p.end()
