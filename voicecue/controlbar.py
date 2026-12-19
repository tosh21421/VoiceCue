"""小控制條：補充框透明度拉條（數字越大越透明，會記住）、截圖開關、狀態列、收起／留住補充框、試框／設定／隱藏／關閉。

控制條本身的透明度在設定裡另外調（set_bar_transparency），跟補充框分開。

不搶焦點：點它時簡報不會失去焦點（Windows 上用 WS_EX_NOACTIVATE）。
可以用滑鼠按住左邊的「⋮⋮」拖到想放的位置，位置也會記住。
可以把 .pptx／.pdf／.docx 拖到控制條上直接讀進來；把資料夾拖上來就加進「要搜尋的資料夾」。
"""
from __future__ import annotations

import sys

import os

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout, QWidget

from .config import clamp_transparency

DROP_SUFFIXES = (".pptx", ".pdf", ".docx", ".ppt", ".txt", ".md")

STYLE = """
QWidget#bar { background: rgba(32,36,40,220); border: 1px solid rgba(255,255,255,60); border-radius: 8px; }
QWidget#bar[dropping="true"] { border: 2px dashed #e8251a; background: rgba(60,40,40,235); }
QLabel { color: #f2f2f2; font-size: 13px; }
QLabel#status { color: #c9d1d9; font-size: 12px; }
QLabel#model { color: #8b949e; font-size: 11px; }
QLabel#grip { color: #8b949e; font-size: 14px; padding: 0 2px; }
QPushButton { color: #f2f2f2; background: rgba(255,255,255,30); border: none; border-radius: 4px;
              padding: 3px 8px; font-size: 12px; }
QPushButton:hover { background: rgba(255,255,255,60); }
QPushButton:disabled { color: rgba(255,255,255,90); background: rgba(255,255,255,12); }
QPushButton#pin:checked { background: #e8251a; }
QPushButton#custop { background: #e8251a; color: #ffffff; font-weight: 700; }
QPushButton#meet:checked { background: #b62324; color: #ffffff; }
QPushButton#modes:checked { background: #b62324; color: #ffffff; }
QPushButton#shot { background: rgba(255,255,255,18); color: #c9d1d9; }
QPushButton#shot:checked { background: #e8251a; color: #ffffff; }
QSlider::groove:horizontal { height: 6px; background: rgba(255,255,255,50); border-radius: 3px; }
QSlider::sub-page:horizontal { background: #e8251a; border-radius: 3px; }
QSlider::handle:horizontal { width: 14px; margin: -5px 0; background: #ffffff; border-radius: 7px; }
"""


class ControlBar(QWidget):
    transparencyChanged = Signal(int)     # 拖動中即時通知（給補充框）
    transparencyCommitted = Signal(int)   # 放開後通知（給設定存檔）
    testRequested = Signal()
    settingsRequested = Signal()
    quitRequested = Signal()
    dismissRequested = Signal()           # 收起補充框
    pinRequested = Signal()               # 留住／取消留住補充框
    shotToggled = Signal(bool)            # 附上螢幕截圖 開／關
    hideRequested = Signal()              # 把控制條藏起來
    cuStopRequested = Signal()            # computer-use 動手中按「停止」
    meetingRequested = Signal()           # 打開／關掉會議小抄
    modesRequested = Signal(object)       # 按「模式」：送出按鈕位置（螢幕座標），主程式在那裡開選單
    moved = Signal(int, int)
    pathsDropped = Signal(list)           # 拖進來的檔案或資料夾（完整路徑）

    def __init__(self, transparency: int = 60, font_family: str = "Microsoft JhengHei UI"):
        super().__init__(None)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                            | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setStyleSheet(STYLE + f"* {{ font-family: '{font_family}'; }}")
        self._drag_from: QPoint | None = None

        bar = QWidget(self)
        bar.setObjectName("bar")
        self._bar = bar
        self.setAcceptDrops(True)
        self.setToolTip("可以把簡報檔（.pptx/.pdf/.docx）或資料夾拖到這裡")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(bar)
        col = QVBoxLayout(bar)
        col.setContentsMargins(8, 6, 8, 6)
        col.setSpacing(4)

        row = QHBoxLayout()
        row.setSpacing(6)
        self.grip = QLabel("⋮⋮")
        self.grip.setObjectName("grip")
        self.grip.setToolTip("按住拖動控制條")
        self.grip.setCursor(Qt.SizeAllCursor)
        row.addWidget(self.grip)
        frame_label = QLabel("框透明度")
        frame_label.setToolTip("這是補充框（灰框）的透明度；控制條本身的透明度在 ⚙ → 控制條與熱鍵")
        row.addWidget(frame_label)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, 95)
        self.slider.setSingleStep(5)
        self.slider.setPageStep(10)
        self.slider.setFixedWidth(130)
        self.slider.setFocusPolicy(Qt.NoFocus)
        self.slider.setToolTip("數字越大越透明；會記住，下次照這個值顯示")
        row.addWidget(self.slider)
        self.value_label = QLabel()
        self.value_label.setFixedWidth(38)
        row.addWidget(self.value_label)
        self.btn_dismiss = QPushButton("收起")
        self.btn_dismiss.setToolTip("馬上關掉畫面上的補充框（熱鍵 F9）")
        self.btn_pin = QPushButton("留住")
        self.btn_pin.setObjectName("pin")
        self.btn_pin.setCheckable(True)
        self.btn_pin.setToolTip("讓補充框留在畫面上、不自動消失，方便討論；再按一次取消（熱鍵 Shift+F9）")
        for b in (self.btn_dismiss, self.btn_pin):
            b.setFocusPolicy(Qt.NoFocus)
            row.addWidget(b)
        self.btn_cu_stop = QPushButton("停止動手")
        self.btn_cu_stop.setObjectName("custop")
        self.btn_cu_stop.setFocusPolicy(Qt.NoFocus)
        self.btn_cu_stop.setToolTip("停止 computer-use（熱鍵 F9，或把滑鼠甩到螢幕左上角）")
        self.btn_cu_stop.hide()
        row.addWidget(self.btn_cu_stop)
        self.btn_shot = QPushButton("截圖 開")
        self.btn_shot.setObjectName("shot")
        self.btn_shot.setCheckable(True)
        self.btn_shot.setFocusPolicy(Qt.NoFocus)
        row.addWidget(self.btn_shot)
        self.btn_meet = QPushButton("會議")
        self.btn_meet.setObjectName("meet")
        self.btn_meet.setCheckable(True)
        self.btn_meet.setFocusPolicy(Qt.NoFocus)
        self.btn_meet.setToolTip("打開會議小抄：別人講話時列出專有名詞解釋、幫你想怎麼回答（只有你看得到）")
        row.addWidget(self.btn_meet)
        self.btn_modes = QPushButton("模式")
        self.btn_modes.setObjectName("modes")
        self.btn_modes.setCheckable(True)
        self.btn_modes.setFocusPolicy(Qt.NoFocus)
        self.btn_modes.setToolTip("開／關自訂模式：翻譯、研討會，或你自己新增的模式")
        row.addWidget(self.btn_modes)
        self.btn_test = QPushButton("試框")
        self.btn_test.setToolTip("在右上角秀一個示範框，看透明度合不合適")
        self.btn_settings = QPushButton("⚙")
        self.btn_settings.setToolTip("設定")
        self.btn_hide = QPushButton("隱藏")
        self.btn_hide.setToolTip("把控制條藏起來；用熱鍵（預設 Ctrl+F9）或工作列右下角的圖示叫回來")
        self.btn_quit = QPushButton("✕")
        self.btn_quit.setToolTip("關閉程式")
        for b in (self.btn_test, self.btn_settings, self.btn_hide, self.btn_quit):
            b.setFocusPolicy(Qt.NoFocus)
            row.addWidget(b)
        col.addLayout(row)
        self.status = QLabel("按住 F8 說話")
        self.status.setObjectName("status")
        self.status.setFixedWidth(400)
        col.addWidget(self.status)
        self.model_label = QLabel("模型：讀取中…")
        self.model_label.setObjectName("model")
        self.model_label.setFixedWidth(400)
        col.addWidget(self.model_label)

        self.set_transparency(transparency)
        self.slider.valueChanged.connect(self._on_value)
        self.slider.sliderReleased.connect(lambda: self.transparencyCommitted.emit(self.slider.value()))
        self.btn_test.clicked.connect(self.testRequested)
        self.btn_settings.clicked.connect(self.settingsRequested)
        self.btn_quit.clicked.connect(self.quitRequested)
        self.btn_hide.clicked.connect(self.hideRequested)
        self.btn_shot.clicked.connect(lambda checked: self.shotToggled.emit(bool(checked)))
        self.set_shot_state(True)
        self.btn_dismiss.clicked.connect(self.dismissRequested)
        self.btn_cu_stop.clicked.connect(self.cuStopRequested)
        self.btn_meet.clicked.connect(lambda: (self.btn_meet.setChecked(self._meeting_on), self.meetingRequested.emit()))
        self.btn_modes.clicked.connect(lambda: (self.btn_modes.setChecked(bool(self._modes_running)),
                                                self.modesRequested.emit(
                                                    self.btn_modes.mapToGlobal(self.btn_modes.rect().bottomLeft()))))
        self._cu_enabled = False
        self._model_text, self._model_tip = "讀取中…", ""
        self.btn_pin.clicked.connect(lambda _checked=False: self.pinRequested.emit())
        self.set_box_state(False, False)

    def set_box_state(self, visible: bool, pinned: bool) -> None:
        """補充框不在畫面上時兩顆按鈕變灰；留住時按鈕變紅、字改成「取消留住」。"""
        self.btn_dismiss.setEnabled(visible)
        self.btn_pin.setEnabled(visible)
        self.btn_pin.blockSignals(True)
        self.btn_pin.setChecked(bool(visible and pinned))
        self.btn_pin.blockSignals(False)
        self.btn_pin.setText("取消留住" if visible and pinned else "留住")

    def set_shot_state(self, on: bool, hotkey: str = "Shift+F8") -> None:
        """截圖開關的樣子：開＝紅底「截圖 開」，關＝灰底「截圖 關」。"""
        self.btn_shot.blockSignals(True)
        self.btn_shot.setChecked(bool(on))
        self.btn_shot.blockSignals(False)
        self.btn_shot.setText("截圖 開" if on else "截圖 關")
        if on:
            tip = ("附上螢幕截圖：開。按 F8 時會截投影螢幕整個畫面一起送給大腦，"
                   "貼成圖片的表格、圖表也看得懂，框也比較準；但那個螢幕上的通知、聊天視窗也會一起送出。")
        else:
            tip = ("附上螢幕截圖：關。只送簡報文字、資料夾段落和你說的話；"
                   "貼成圖片的表格和圖表看不到，講的時候記得說頁碼。")
        self.btn_shot.setToolTip(tip + f"\n點一下或按 {hotkey} 切換。")

    def set_bar_transparency(self, value: int) -> None:
        """控制條本身的透明度（0～80，越大越透明），跟補充框分開。"""
        from .config import clamp_bar_transparency
        self.setWindowOpacity(1.0 - clamp_bar_transparency(value) / 100.0)

    # 拉條值 ↔ 顯示
    def set_transparency(self, value: int) -> None:
        v = clamp_transparency(value)
        self.slider.blockSignals(True)
        self.slider.setValue(v)
        self.slider.blockSignals(False)
        self.value_label.setText(f"{v}%")

    def _on_value(self, v: int) -> None:
        self.value_label.setText(f"{v}%")
        self.transparencyChanged.emit(v)
        if not self.slider.isSliderDown():
            # 點在軌道上或用鍵盤調整：沒有「放開」事件，直接存
            self.transparencyCommitted.emit(v)

    def set_cu_enabled(self, on: bool) -> None:
        self._cu_enabled = bool(on)
        self.set_model(self._model_text, self._model_tip)

    _meeting_on = False

    def set_meeting(self, listening: bool) -> None:
        """會議模式正在聽電腦聲音時，「會議」鈕變紅色。"""
        self._meeting_on = bool(listening)
        self.btn_meet.setChecked(self._meeting_on)
        self.btn_meet.setText("會議 ●" if self._meeting_on else "會議")

    _modes_running: list = []

    def set_modes_running(self, names: list) -> None:
        """有模式正在聽時，「模式」鈕變紅色並顯示幾個。"""
        self._modes_running = list(names)
        n = len(self._modes_running)
        self.btn_modes.setChecked(n > 0)
        self.btn_modes.setText(f"模式 ●{n if n > 1 else ''}" if n else "模式")
        self.btn_modes.setToolTip("正在聽：" + "、".join(self._modes_running) if n else
                                  "開／關自訂模式：翻譯、研討會，或你自己新增的模式")

    def set_cu_running(self, on: bool) -> None:
        self.btn_cu_stop.setVisible(bool(on))

    def set_model(self, text: str, tooltip: str = "") -> None:
        """顯示現在是誰在回答（雲端哪個 Claude／本機哪個伺服器和模型）。"""
        self._model_text, self._model_tip = text, tooltip
        full = "模型：" + text + ("｜computer-use 開" if getattr(self, "_cu_enabled", False) else "")
        fm = self.model_label.fontMetrics()
        self.model_label.setText(fm.elidedText(full, Qt.ElideRight, self.model_label.width()))
        self.model_label.setToolTip(full + ("\n" + tooltip if tooltip else ""))

    def set_status(self, text: str) -> None:
        fm = self.status.fontMetrics()
        self.status.setText(fm.elidedText(text, Qt.ElideRight, self.status.width()))
        self.status.setToolTip(text)

    # 拖檔進來
    @staticmethod
    def drop_paths(mime) -> list[str]:
        if mime is None or not mime.hasUrls():
            return []
        out = []
        for u in mime.urls():
            if u.isLocalFile():
                p = u.toLocalFile()
                if p and (os.path.isdir(p) or os.path.splitext(p)[1].lower() in DROP_SUFFIXES):
                    out.append(os.path.normpath(p))
        return out

    def _set_dropping(self, on: bool) -> None:
        self._bar.setProperty("dropping", "true" if on else "false")
        self._bar.style().unpolish(self._bar)
        self._bar.style().polish(self._bar)

    def dragEnterEvent(self, e):  # noqa: N802
        if self.drop_paths(e.mimeData()):
            e.acceptProposedAction()
            self._set_dropping(True)
            self.set_status("放開就讀進來")
        else:
            e.ignore()

    def dragMoveEvent(self, e):  # noqa: N802
        if self.drop_paths(e.mimeData()):
            e.acceptProposedAction()

    def dragLeaveEvent(self, e):  # noqa: N802
        self._set_dropping(False)

    def dropEvent(self, e):  # noqa: N802
        self._set_dropping(False)
        paths = self.drop_paths(e.mimeData())
        if paths:
            e.acceptProposedAction()
            self.pathsDropped.emit(paths)

    # 拖動
    def mousePressEvent(self, e):  # noqa: N802
        if e.button() == Qt.LeftButton:
            self._drag_from = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):  # noqa: N802
        if self._drag_from is not None:
            self.move(e.globalPosition().toPoint() - self._drag_from)

    def mouseReleaseEvent(self, e):  # noqa: N802
        if self._drag_from is not None:
            self._drag_from = None
            self.moved.emit(self.x(), self.y())

    def showEvent(self, e):  # noqa: N802
        super().showEvent(e)
        if sys.platform == "win32":
            try:
                import ctypes
                hwnd = int(self.winId())
                GWL_EXSTYLE, WS_EX_NOACTIVATE = -20, 0x08000000
                u = ctypes.windll.user32
                u.SetWindowLongW(hwnd, GWL_EXSTYLE, u.GetWindowLongW(hwnd, GWL_EXSTYLE) | WS_EX_NOACTIVATE)
            except Exception:
                pass
