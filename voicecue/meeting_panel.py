"""會議模式的小窗：上面是「回答問題」，下面是「名詞小抄」。

- 預設在分享螢幕、錄影、截圖時看不到（Windows 10 2004 以後支援），只有你自己看得到。
  標題列的「截圖」按鈕可以馬上切換看不到／看得到，會記住。
- 可以拖標題列移動、拖右下角改大小，位置和大小會記住。
"""
from __future__ import annotations

import html
import logging
import time

from PySide6.QtCore import QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QPushButton, QSizeGrip, QTextBrowser, QVBoxLayout,
                               QWidget)

from . import winutil

QSS = """
QWidget#meetCard { background: rgba(24, 27, 32, 240); border: 1px solid #3a3f47; border-radius: 12px; }
QLabel { color: #e6edf3; font-size: 13px; }
QLabel#title { font-size: 15px; font-weight: 700; color: #ffffff; }
QLabel#status { font-size: 12px; color: #8b949e; }
QLabel#section { font-size: 12px; color: #8b949e; font-weight: 700; }
QLabel#heard { font-size: 12px; color: #9da7b3; }
QLabel#answer { font-size: 14px; color: #ffffff; }
QLabel#rec { font-size: 14px; color: #ff7b72; font-weight: 700; }
QLabel#err { font-size: 13px; color: #f2cc60; }
QTextBrowser { background: transparent; border: none; color: #e6edf3; font-size: 13px; }
QPushButton { color: #e6edf3; background: #30363d; border: 1px solid #484f58; border-radius: 6px;
              padding: 4px 10px; font-size: 13px; }
QPushButton:hover { background: #3b424b; }
QPushButton:checked { background: #1f6feb; border-color: #1f6feb; color: white; }
QPushButton#rec { background: #b62324; border-color: #da3633; color: white; font-weight: 700; }
QPushButton#rec:hover { background: #da3633; }
QPushButton#close { padding: 2px 8px; }
QPushButton#share { padding: 2px 8px; font-size: 12px; }
"""

W, H = 380, 480
log = logging.getLogger("voicecue")


class MeetingPanel(QWidget):
    glossaryToggled = Signal(bool)
    answerRequested = Signal()
    clearRequested = Signal()
    closeRequested = Signal()
    shareToggled = Signal(bool)     # True = 截圖看不到

    def __init__(self, settings, font_family: str = "Microsoft JhengHei UI"):
        super().__init__(None)
        self.s = settings
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFont(QFont(font_family, 10))
        self.setWindowTitle("會議小抄")
        self._names: list[str] = []
        self._rows: list[str] = []
        self._answer = ""
        self._drag: QPoint | None = None
        self.hidden_from_share = False
        self._share_failed = False
        self._excluded_win = 0      # 哪個視窗代號被設成截圖看不到
        self.rebuilt = 0

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.card = QWidget(self)
        self.card.setObjectName("meetCard")
        self.card.setStyleSheet(QSS)
        outer.addWidget(self.card)
        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(14, 10, 14, 8)
        lay.setSpacing(6)

        head = QHBoxLayout()
        self.title = QLabel("會議小抄"); self.title.setObjectName("title")
        self.title.setToolTip("拖這裡可以移動")
        self.btn_close = QPushButton("✕"); self.btn_close.setObjectName("close")
        self.btn_close.setToolTip("關掉小窗（名詞小抄也會停）")
        self.btn_share = QPushButton(); self.btn_share.setObjectName("share")
        self.btn_share.setFocusPolicy(Qt.NoFocus)
        head.addWidget(self.title, 1)
        head.addWidget(self.btn_share)
        head.addWidget(self.btn_close)
        lay.addLayout(head)

        row = QHBoxLayout()
        self.btn_answer = QPushButton("🎙 錄問題")
        self.btn_answer.setToolTip("對方一開口就按；對方講完安靜幾秒會自動停，也可以再按一次提早停")
        self.btn_gloss = QPushButton("名詞小抄")
        self.btn_gloss.setCheckable(True)
        self.btn_gloss.setToolTip("打開後持續聽電腦播出的聲音，自動列出專有名詞的解釋")
        self.btn_clear = QPushButton("清空")
        for b in (self.btn_answer, self.btn_gloss, self.btn_clear, self.btn_close):
            b.setFocusPolicy(Qt.NoFocus)
        row.addWidget(self.btn_answer)
        row.addWidget(self.btn_gloss)
        row.addStretch(1)
        row.addWidget(self.btn_clear)
        lay.addLayout(row)

        self.status = QLabel(""); self.status.setObjectName("status"); self.status.setWordWrap(True)
        lay.addWidget(self.status)

        # 回答問題
        self.answer_box = QWidget()
        al = QVBoxLayout(self.answer_box)
        al.setContentsMargins(0, 4, 0, 4)
        al.setSpacing(4)
        self.rec = QLabel(); self.rec.setObjectName("rec"); self.rec.setWordWrap(True)
        self.heard = QLabel(); self.heard.setObjectName("heard"); self.heard.setWordWrap(True)
        self.answer = QLabel(); self.answer.setObjectName("answer"); self.answer.setWordWrap(True)
        self.answer.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.err = QLabel(); self.err.setObjectName("err"); self.err.setWordWrap(True)
        for w in (self.rec, self.heard, self.answer, self.err):
            al.addWidget(w)
            w.hide()
        lay.addWidget(self.answer_box)
        self.answer_box.hide()

        self.sec = QLabel("名詞小抄（新的在上面）"); self.sec.setObjectName("section")
        lay.addWidget(self.sec)
        self.list = QTextBrowser()
        self.list.setOpenLinks(False)
        lay.addWidget(self.list, 1)
        self._empty_hint()

        grip_row = QHBoxLayout()
        grip_row.addStretch(1)
        grip_row.addWidget(QSizeGrip(self.card))
        lay.addLayout(grip_row)

        self.btn_close.clicked.connect(self.closeRequested.emit)
        self.btn_answer.clicked.connect(self.answerRequested.emit)
        self.btn_gloss.clicked.connect(lambda on: self.glossaryToggled.emit(bool(on)))
        self.btn_clear.clicked.connect(self.clearRequested.emit)
        self.btn_share.clicked.connect(self._on_share_clicked)
        self._refresh_share_button()
        self._top = QTimer(self)
        self._top.timeout.connect(lambda: winutil.keep_topmost(int(self.winId())))
        self._save = QTimer(self)
        self._save.setSingleShot(True)
        self._save.timeout.connect(self._save_geometry)
        self.setMinimumSize(300, 260)
        self.resize(*self._saved_size())

    # ---- 位置
    def _saved_size(self):
        g = list(getattr(self.s, "meet_panel_geom", []) or [])
        if len(g) == 4 and g[2] >= 300 and g[3] >= 260:
            return g[2], g[3]
        return W, H

    def _place(self) -> None:
        g = list(getattr(self.s, "meet_panel_geom", []) or [])
        screens = QGuiApplication.screens()
        if len(g) == 4 and any(sc.geometry().contains(g[0] + 20, g[1] + 20) for sc in screens):
            self.move(g[0], g[1])
            return
        scr = QGuiApplication.primaryScreen()
        a = scr.availableGeometry() if scr else QRect(0, 0, 1280, 800)
        self.move(a.x() + 24, a.y() + max(24, a.height() - self.height() - 120))

    def _save_geometry(self) -> None:
        self.s.meet_panel_geom = [self.x(), self.y(), self.width(), self.height()]
        try:
            self.s.save()
        except Exception:
            pass

    def moveEvent(self, e):  # noqa: N802
        super().moveEvent(e)
        if self.isVisible():
            self._save.start(800)

    def resizeEvent(self, e):  # noqa: N802
        super().resizeEvent(e)
        if self.isVisible():
            self._save.start(800)

    def mousePressEvent(self, e):  # noqa: N802
        if e.button() == Qt.LeftButton and e.position().y() < 40:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):  # noqa: N802
        if self._drag is not None:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, e):  # noqa: N802
        self._drag = None

    # ---- 顯示／隱藏
    def show_panel(self) -> None:
        if not self.isVisible():
            self._place()
        self.show()
        self.raise_()
        self.apply_share_setting()
        self._top.start(2000)

    # ---- 截圖看不到／看得到
    def hide_from_share_wanted(self) -> bool:
        return bool(getattr(self.s, "meet_hide_from_share", True))

    def apply_share_setting(self) -> None:
        """照設定套用到視窗；小窗沒開時只更新按鈕，下次打開才套用。

        有些電腦把「截圖看不到」改回「看得到」後 Windows 不會真的解除（v0.8.1 實際遇到），
        所以曾經設成看不到的視窗要改回看得到時，直接把視窗重建一次，新視窗本來就沒有這個設定。"""
        want = self.hide_from_share_wanted()
        if self.isVisible():
            if not want and self._excluded_win and self._excluded_win == int(self.winId()):
                self._rebuild_native_window()
            wid = int(self.winId())
            ok = winutil.set_exclude_from_capture(wid, want)
            self._excluded_win = wid if (want and ok) else 0
            self.hidden_from_share = ok and want
            self._share_failed = want and not ok
            back = winutil.get_display_affinity(wid)
            log.info("會議小窗截圖設定：要%s；Windows 回報%s；讀回的值 %s",
                     "看不到" if want else "看得到", "成功" if ok else "失敗",
                     "讀不到" if back is None else hex(back))
        self._refresh_share_button()

    def _rebuild_native_window(self) -> None:
        geo = self.geometry()
        self.rebuilt += 1
        self.hide()
        self.destroy(True, True)
        self.setGeometry(geo)
        self.show()
        self.raise_()
        log.info("會議小窗：重建視窗，清掉「截圖看不到」")

    def set_hide_from_share(self, hide: bool) -> None:
        self.s.meet_hide_from_share = bool(hide)
        try:
            self.s.save()
        except Exception:
            pass
        self.apply_share_setting()

    def _on_share_clicked(self) -> None:
        hide = not self.hide_from_share_wanted()
        self.set_hide_from_share(hide)
        self.set_status("截圖、錄影、分享螢幕：現在看不到這個小窗" if hide
                        else "截圖、錄影、分享螢幕：現在看得到這個小窗")
        self.shareToggled.emit(hide)

    def _refresh_share_button(self) -> None:
        hide = self.hide_from_share_wanted()
        if hide:
            self.btn_share.setText("🔒 截圖看不到")
            tip = "現在分享螢幕、錄影、截圖都拍不到這個小窗（只有你看得到）。按一下改成看得到。"
            if getattr(self, "_share_failed", False):
                tip += "\n注意：這台電腦沒有成功設定，可能是 Windows 太舊（要 Windows 10 2004 以後）。"
        else:
            self.btn_share.setText("📷 截圖看得到")
            tip = "現在截圖、錄影、分享螢幕都拍得到這個小窗。按一下改回看不到。"
        self.btn_share.setToolTip(tip)

    def hide_panel(self) -> None:
        self._top.stop()
        if self.isVisible():
            self._save_geometry()
        self.hide()

    def set_status(self, text: str) -> None:
        self.status.setText(text)

    def set_glossary_on(self, on: bool) -> None:
        self.btn_gloss.setChecked(on)
        self.btn_gloss.setText("名詞小抄：開" if on else "名詞小抄")

    # ---- 名詞
    def _empty_hint(self) -> None:
        self.list.setHtml("<p style='color:#8b949e'>按「名詞小抄」開始。別人講到專有名詞時，這裡會列出一句白話解釋。</p>")

    def term_names(self) -> list[str]:
        return list(self._names)

    def add_terms(self, items) -> None:
        stamp = time.strftime("%H:%M")
        for term, desc in items:
            self._names.append(term)
            self._rows.insert(0, f"<p style='margin:0 0 6px 0'><b style='color:#79c0ff'>{html.escape(term)}</b>"
                                 f"<span style='color:#6e7681'>　{stamp}</span><br>{html.escape(desc)}</p>")
        self._rows = self._rows[:200]
        self.list.setHtml("".join(self._rows))
        self.list.verticalScrollBar().setValue(0)

    def clear_terms(self) -> None:
        self._names.clear()
        self._rows.clear()
        self._empty_hint()
        self._answer = ""
        for w in (self.rec, self.heard, self.answer, self.err):
            w.hide()
        self.answer_box.hide()

    # ---- 回答問題
    def _show_only(self, *ws) -> None:
        self.answer_box.show()
        for w in (self.rec, self.heard, self.answer, self.err):
            w.setVisible(w in ws)

    def show_recording(self) -> None:
        self._answer = ""
        self.btn_answer.setText("⏹ 停止並回答")
        self.btn_answer.setObjectName("rec")
        self.btn_answer.setStyleSheet(QSS)
        self.rec.setStyleSheet("")
        self.rec.setText("🔴 錄音中 0:00　對方講完會自動停")
        self._show_only(self.rec)

    def set_recording_time(self, secs: float, quiet: float) -> None:
        s = int(secs)
        self.rec.setText(f"🔴 錄音中 {s // 60}:{s % 60:02d}　對方安靜 {quiet:g} 秒會自動停，也可以再按一次")

    def _reset_button(self) -> None:
        self.btn_answer.setText("🎙 錄問題")
        self.btn_answer.setObjectName("")
        self.btn_answer.setStyleSheet(QSS)

    def show_thinking(self, why: str, secs: float) -> None:
        self._reset_button()
        self.btn_answer.setText("想回答中…")
        self.rec.setText(f"{why}，錄了 {secs:.0f} 秒，正在轉文字、想回答…")
        self.rec.setStyleSheet("color:#79c0ff; font-size:13px;")
        self._show_only(self.rec)

    def set_heard(self, heard: str) -> None:
        self.heard.setText("對方說：" + heard)
        self._show_only(self.rec, self.heard)

    def append_answer(self, text: str) -> None:
        self._answer += text
        self.answer.setText(self._answer.strip())
        self._show_only(self.rec, self.heard, self.answer)

    def answer_finished(self) -> None:
        self._reset_button()
        self.rec.setText(f"回答好了（{time.strftime('%H:%M')}）")
        self._show_only(self.rec, self.heard, self.answer)

    def show_answer_error(self, msg: str) -> None:
        self._reset_button()
        self.rec.setStyleSheet("")
        self.err.setText(msg)
        vis = [self.err]
        if self.heard.text() and self.heard.isVisible():
            vis.insert(0, self.heard)
        self._show_only(*vis)
