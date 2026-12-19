"""設定視窗的「模式」分頁（1.2.0）：左邊是模式清單，右邊編輯選到的那一個。

右邊照「聽哪裡 → 什麼時候聽 → 聽到後做什麼 → 結果放哪」四個步驟排，每一步用大按鈕選；
上面一條流程列用一句話說出這個模式會做什麼；不常改的（語言、停頓秒數、大腦…）收在「進階設定」。
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTime, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDoubleSpinBox, QFrame, QGridLayout, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit,
                               QPushButton, QSizePolicy, QSpinBox, QTimeEdit, QToolButton, QVBoxLayout, QWidget)

from . import modes as M

ACCENT = "#E8251A"
ACTION_ICON = {"cue": "🎯", "translate": "🌐", "seminar": "❓", "custom": "✍️", "notes": "📝"}
MORE_TEXT = "進階設定（講的語言、斷句、字幕大小、用哪個大腦）"

TAB_QSS_TEMPLATE = """
QPushButton#choice {{ background: #ffffff; border: 1px solid #d1d5db; border-radius: 8px; padding: 8px 10px;
                      text-align: left; color: #374151; }}
QPushButton#choice:hover {{ border-color: #9ca3af; background: #f9fafb; }}
QPushButton#choice:checked {{ border: 2px solid {ACCENT}; background: #fff5f4; color: #111827; font-weight: 700; }}
QPushButton#choice:disabled {{ color: #c0c4cc; background: #f9fafb; border-color: #eceef1; }}
QLabel#stepNum {{ background: {ACCENT}; color: #ffffff; border-radius: 11px; font-weight: 700;
                  min-width: 22px; max-width: 22px; min-height: 22px; max-height: 22px; }}
QLabel#stepTitle {{ font-size: 10.5pt; font-weight: 700; color: #111827; }}
QFrame#flow {{ background: #fff7ed; border: 1px solid #fed7aa; border-radius: 10px; }}
QLabel#chip {{ background: #ffffff; border: 1px solid #fdba74; border-radius: 12px; padding: 3px 10px; color: #7c2d12; }}
QLabel#arrow {{ color: #fb923c; font-weight: 700; }}
QLabel#flowTitle {{ color: #9a3412; font-size: 9pt; }}
QLineEdit#bigName {{ font-size: 12pt; font-weight: 700; border: 1px solid #e5e7eb; background: #ffffff;
                     border-radius: 6px; padding: 5px 8px; }}
QLineEdit#bigName:focus {{ border: 1px solid {ACCENT}; }}
QToolButton#more {{ border: none; color: #4b5563; font-weight: 600; padding: 4px 0; }}
QToolButton#more:hover {{ color: {ACCENT}; }}
QLabel#warn {{ background: #fffbeb; border: 1px solid #fde68a; border-radius: 6px; padding: 6px 10px; color: #92400e; }}
QListWidget#modeList {{ border: none; background: transparent; outline: none; }}
QListWidget#modeList::item {{ border: 2px solid #e5e7eb; border-radius: 8px; padding: 8px 6px; margin: 0 0 6px 0;
                              background: #ffffff; color: #1f2937; }}
QListWidget#modeList::item:selected {{ border: 2px solid {ACCENT}; background: #fff5f4; color: #111827; }}
QListWidget#modeList::indicator {{ width: 16px; height: 16px; border: 1px solid #9ca3af; border-radius: 4px;
                                   background: #ffffff; }}
QListWidget#modeList::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; image: url("{CHECK}"); }}
"""


def _check_file() -> str:
    """清單打勾框裡的白色勾勾：第一次用時畫成小圖檔（放在暫存資料夾）。"""
    import os
    import tempfile
    from PySide6.QtGui import QImage
    d = os.path.join(tempfile.gettempdir(), "voicecue-ui")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, "check-white.png")
    if not os.path.exists(path):
        img = QImage(16, 16, QImage.Format_ARGB32)
        img.fill(0)
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor("#ffffff"), 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPolyline([QPointF(3.5, 8.5), QPointF(6.8, 11.5), QPointF(12.5, 4.8)])
        p.end()
        img.save(path)
    return path.replace("\\", "/")


def tab_style() -> str:
    return TAB_QSS_TEMPLATE.format(ACCENT=ACCENT, CHECK=_check_file())


def _hint(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("hint")
    lab.setWordWrap(True)
    return lab


class ChoiceGroup(QWidget):
    """一排大按鈕，一次只能按一個。用法跟 QComboBox 差不多（addItem、currentData、findData…）。"""

    currentIndexChanged = Signal(int)

    def __init__(self, columns: int = 4, parent=None):
        super().__init__(parent)
        self.columns = columns
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(8)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons: list[QPushButton] = []
        self.datas: list = []
        self.group.idClicked.connect(self._clicked)
        self._cur = -1

    def addItem(self, label: str, data=None, sub: str = "") -> None:  # noqa: N802
        b = QPushButton(label + (f"\n{sub}" if sub else ""))
        b.setObjectName("choice")
        b.setCheckable(True)
        b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        b.setMinimumHeight(54 if sub else 38)
        i = len(self.buttons)
        self.group.addButton(b, i)
        self.grid.addWidget(b, i // self.columns, i % self.columns)
        self.buttons.append(b)
        self.datas.append(data)

    def clear(self) -> None:
        for b in self.buttons:
            self.group.removeButton(b)
            self.grid.removeWidget(b)
            b.hide()
            b.setParent(None)
            b.deleteLater()
        self.buttons, self.datas, self._cur = [], [], -1

    def count(self) -> int:
        return len(self.buttons)

    def itemData(self, i: int):  # noqa: N802
        return self.datas[i] if 0 <= i < len(self.datas) else None

    def itemText(self, i: int) -> str:  # noqa: N802
        return self.buttons[i].text() if 0 <= i < len(self.buttons) else ""

    def findData(self, data) -> int:  # noqa: N802
        try:
            return self.datas.index(data)
        except ValueError:
            return -1

    def currentIndex(self) -> int:  # noqa: N802
        return self._cur

    def currentData(self):  # noqa: N802
        return self.itemData(self._cur)

    def setCurrentIndex(self, i: int) -> None:  # noqa: N802
        if not 0 <= i < len(self.buttons) or i == self._cur:
            return
        self.buttons[i].setChecked(True)
        self._cur = i
        if not self.signalsBlocked():
            self.currentIndexChanged.emit(i)

    def setItemEnabled(self, i: int, on: bool) -> None:  # noqa: N802
        if 0 <= i < len(self.buttons):
            self.buttons[i].setEnabled(on)

    def _clicked(self, i: int) -> None:
        if i != self._cur:
            self._cur = i
            self.currentIndexChanged.emit(i)


_QT_KEYS = {Qt.Key_Space: "space", Qt.Key_Up: "up", Qt.Key_Down: "down", Qt.Key_Left: "left", Qt.Key_Right: "right",
            Qt.Key_Home: "home", Qt.Key_End: "end", Qt.Key_PageUp: "page_up", Qt.Key_PageDown: "page_down",
            Qt.Key_Insert: "insert", Qt.Key_Pause: "pause", Qt.Key_Return: "enter", Qt.Key_Enter: "enter"}
HOTKEY_PLACEHOLDER = "點這裡，再按你想用的組合鍵（例如 Ctrl+Alt+T）"


class HotkeyEdit(QLineEdit):
    """點一下再按組合鍵就填好（按 Ctrl+Alt+T 會填成 ctrl+alt+t）；Backspace 或 Delete 清空。也可以直接打字。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setPlaceholderText(HOTKEY_PLACEHOLDER)

    @staticmethod
    def combo_name(key: int, mods) -> str:
        """把按下的鍵換成設定檔用的寫法；不是熱鍵（例如單獨一個字母）回傳空字串。"""
        if Qt.Key_F1 <= key <= Qt.Key_F24:
            name = f"f{key - Qt.Key_F1 + 1}"
        elif Qt.Key_A <= key <= Qt.Key_Z or Qt.Key_0 <= key <= Qt.Key_9:
            name = chr(key).lower()
        else:
            name = _QT_KEYS.get(key, "")
        if not name:
            return ""
        parts = [p for p, flag in (("ctrl", Qt.ControlModifier), ("alt", Qt.AltModifier),
                                   ("shift", Qt.ShiftModifier)) if mods & flag]
        if not parts and not name.startswith("f"):
            return ""        # 單獨一個字母或空白鍵當熱鍵太容易誤按
        return "+".join(parts + [name])

    def keyPressEvent(self, e):  # noqa: N802
        k = e.key()
        if k in (Qt.Key_Backspace, Qt.Key_Delete):
            self.setText("")
            return
        if k in (Qt.Key_Tab, Qt.Key_Backtab, Qt.Key_Escape):
            return super().keyPressEvent(e)
        if k in (Qt.Key_Control, Qt.Key_Shift, Qt.Key_Alt, Qt.Key_Meta, Qt.Key_AltGr):
            return
        combo = self.combo_name(k, e.modifiers())
        if combo:
            self.setText(combo)
        else:
            super().keyPressEvent(e)


class RectPreview(QWidget):
    """字幕範圍的小預覽：一個縮小的螢幕，紅框是字幕會出現的地方。點一下＝去畫面上框。"""

    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rect_frac = [0.1, 0.72, 0.8, 0.22]
        self.setFixedSize(176, 99)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("點一下，到畫面上用滑鼠框出字幕要出現的地方")

    def set_rect(self, r: list) -> None:
        self.rect_frac = list(r)
        self.update()

    def mouseReleaseEvent(self, e):  # noqa: N802
        if e.button() == Qt.LeftButton:
            self.clicked.emit()

    def paintEvent(self, _e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        scr = QRectF(2, 2, self.width() - 4, self.height() - 4)
        p.setPen(QPen(QColor("#374151"), 2))
        p.setBrush(QColor("#f3f4f6"))
        p.drawRoundedRect(scr, 6, 6)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#d1d5db"))
        p.drawRect(QRectF(scr.left() + 10, scr.top() + 10, scr.width() * 0.5, 6))
        for i in range(3):
            p.drawRect(QRectF(scr.left() + 14, scr.top() + 24 + i * 9, scr.width() * 0.35, 4))
        x, y, w, h = self.rect_frac
        r = QRectF(scr.left() + x * scr.width(), scr.top() + y * scr.height(), w * scr.width(), h * scr.height())
        p.setBrush(QColor(232, 37, 26, 60))
        p.setPen(QPen(QColor(ACCENT), 2))
        p.drawRoundedRect(r, 3, 3)
        f = QFont(self.font())
        f.setPixelSize(10)
        p.setFont(f)
        p.setPen(QColor("#7f1d1d"))
        p.drawText(r, Qt.AlignCenter, "字幕")


class StepCard(QFrame):
    """一個步驟：紅色圓圈數字＋標題，下面放內容。"""

    def __init__(self, num: int, title: str, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        v = QVBoxLayout(self)
        v.setContentsMargins(14, 10, 14, 12)
        v.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(8)
        n = QLabel(str(num))
        n.setObjectName("stepNum")
        n.setAlignment(Qt.AlignCenter)
        self.title = QLabel(title)
        self.title.setObjectName("stepTitle")
        head.addWidget(n)
        head.addWidget(self.title)
        head.addStretch(1)
        v.addLayout(head)
        self.body = v


def _row(label: str, widget: QWidget, stretch: bool = True) -> QWidget:
    w = QWidget()
    h = QHBoxLayout(w)
    h.setContentsMargins(0, 0, 0, 0)
    h.setSpacing(8)
    lab = QLabel(label)
    lab.setMinimumWidth(92)
    h.addWidget(lab)
    h.addWidget(widget, 1 if stretch else 0)
    if not stretch:
        h.addStretch(1)
    return w


class ModesTab(QWidget):
    changed = Signal()

    def __init__(self, settings, mics: list[str], speakers: list[str], screens: list[str], brains: list,
                 screen_geos: list | None = None, parent=None):
        super().__init__(parent)
        self.setStyleSheet(tab_style())
        self.s = settings
        self.modes: list[M.Mode] = M.normalize(getattr(settings, "modes", []), settings)
        cue = next((m for m in self.modes if m.builtin == "cue"), None)
        self.cue_initial = (cue.hotkey, cue.device) if cue else ("", "")
        self.mics, self.speakers, self.screens = mics, speakers, screens
        self.screen_geos = screen_geos or []
        self._loading = False
        self.picker = None          # 測試時換成假的選範圍

        root = QHBoxLayout(self)
        root.setContentsMargins(4, 4, 8, 4)
        root.setSpacing(12)

        # ---- 左：模式清單
        left = QVBoxLayout()
        left.setSpacing(6)
        lt = QLabel("我的模式")
        lt.setObjectName("cardTitle")
        left.addWidget(lt)
        left.addWidget(_hint("打勾＝啟用。點一個在右邊修改。"))
        self.list = QListWidget()
        self.list.setObjectName("modeList")
        self.list.setMinimumWidth(200)
        self.list.setMaximumWidth(230)
        self.list.setWordWrap(True)
        left.addWidget(self.list, 1)
        self.btn_add = QPushButton("＋ 新增模式")
        self.btn_add.setObjectName("primary")
        left.addWidget(self.btn_add)
        br = QHBoxLayout()
        self.btn_copy = QPushButton("複製")
        self.btn_del = QPushButton("刪除")
        br.addWidget(self.btn_copy)
        br.addWidget(self.btn_del)
        left.addLayout(br)
        root.addLayout(left, 0)

        # ---- 右：編輯
        right = QVBoxLayout()
        right.setSpacing(10)

        head = QHBoxLayout()
        self.name = QLineEdit()
        self.name.setObjectName("bigName")
        self.name.setMaxLength(30)
        self.name.setPlaceholderText("幫這個模式取個名字，例如：英文演講翻譯")
        self.enabled = QCheckBox("啟用")
        head.addWidget(QLabel("名字"))
        head.addWidget(self.name, 1)
        head.addWidget(self.enabled)
        right.addLayout(head)
        self.edit_title = self.name          # 舊名字

        self.flow = QFrame()
        self.flow.setObjectName("flow")
        fl = QVBoxLayout(self.flow)
        fl.setContentsMargins(12, 8, 12, 10)
        fl.setSpacing(6)
        ft = QLabel("這個模式會：")
        ft.setObjectName("flowTitle")
        fl.addWidget(ft)
        self.flow_row = QHBoxLayout()
        self.flow_row.setSpacing(6)
        self.chips: list[QLabel] = []
        for i in range(4):
            c = QLabel("")
            c.setObjectName("chip")
            self.chips.append(c)
            self.flow_row.addWidget(c)
            if i < 3:
                a = QLabel("→")
                a.setObjectName("arrow")
                self.flow_row.addWidget(a)
        self.flow_row.addStretch(1)
        fl.addLayout(self.flow_row)
        right.addWidget(self.flow)

        # ① 聽哪裡
        self.step_src = StepCard(1, "聽哪裡")
        self.source_kind = ChoiceGroup(2)
        self.source_kind.addItem("🎙 麥克風／音效卡", "mic", "台上台下講的話、接混音器的音效卡")
        self.source_kind.addItem("🔊 電腦正在播的聲音", "speaker", "Teams、Zoom、影片、直播")
        self.step_src.body.addWidget(self.source_kind)
        self.source = QComboBox()
        self.source_row = _row("用哪一個", self.source)
        self.step_src.body.addWidget(self.source_row)
        self.source_hint = _hint("")
        self.step_src.body.addWidget(self.source_hint)
        right.addWidget(self.step_src)

        # ② 什麼時候聽
        self.step_when = StepCard(2, "什麼時候聽")
        self.trigger = ChoiceGroup(3)
        self.trigger.addItem("✋ 按住才聽", "hold", "放開就開始處理")
        self.trigger.addItem("⏯ 按一下開始", "toggle", "再按一下停")
        self.trigger.addItem("⏰ 排時間自動", "schedule", "時間到自己開、自己關")
        self.step_when.body.addWidget(self.trigger)
        self.hotkey = HotkeyEdit()
        self.hotkey_row = _row("熱鍵", self.hotkey)
        self.step_when.body.addWidget(self.hotkey_row)
        trow = QHBoxLayout()
        trow.setContentsMargins(0, 0, 0, 0)
        self.t_start = QTimeEdit()
        self.t_start.setDisplayFormat("HH:mm")
        self.t_end = QTimeEdit()
        self.t_end.setDisplayFormat("HH:mm")
        trow.addWidget(self.t_start)
        trow.addWidget(QLabel("到"))
        trow.addWidget(self.t_end)
        trow.addStretch(1)
        tw = QWidget()
        tw.setLayout(trow)
        self.time_row = _row("時間", tw)
        self.step_when.body.addWidget(self.time_row)
        drow = QHBoxLayout()
        drow.setContentsMargins(0, 0, 0, 0)
        drow.setSpacing(4)
        self.days = []
        for ch in M.WEEKDAYS:
            c = QCheckBox(ch)
            self.days.append(c)
            drow.addWidget(c)
        drow.addWidget(_hint("（都不勾＝每天）"))
        drow.addStretch(1)
        dw = QWidget()
        dw.setLayout(drow)
        self.day_row = _row("星期", dw)
        self.step_when.body.addWidget(self.day_row)
        right.addWidget(self.step_when)

        # ③ 聽到後做什麼
        self.step_do = StepCard(3, "聽到後做什麼")
        self.action = ChoiceGroup(2)
        self.step_do.body.addWidget(self.action)
        self.target = QComboBox()
        self.target.setEditable(True)
        for lang in M.TARGET_LANGS:
            self.target.addItem(lang)
        self.target_row = _row("翻成", self.target)
        self.step_do.body.addWidget(self.target_row)
        self.instruction = QPlainTextEdit()
        self.instruction.setFixedHeight(64)
        self.instruction.setPlaceholderText("用一兩句話告訴大腦要怎麼處理，例如：整理成待辦事項，每項寫負責人和期限")
        self.instruction_row = _row("你的指令", self.instruction)
        self.step_do.body.addWidget(self.instruction_row)
        self.do_hint = _hint("")
        self.step_do.body.addWidget(self.do_hint)
        self.cue_note = _hint("這是原本按住 F8 的簡報補充：放開後在投影片上你說的位置畫框寫補充。"
                              "熱鍵和麥克風跟「控制條與熱鍵」「語音」分頁是同一個設定。")
        self.step_do.body.addWidget(self.cue_note)
        right.addWidget(self.step_do)

        # ④ 結果放哪
        self.step_out = StepCard(4, "結果放哪")
        self.output = ChoiceGroup(2)
        self.output.addItem("🪟 我自己的小窗", "panel", "可以拖到旁邊，分享螢幕時別人看不到")
        self.output.addItem("💬 疊在畫面上當字幕", "subtitle", "顯示在你框的範圍，滑鼠點得穿")
        self.step_out.body.addWidget(self.output)
        rw = QWidget()
        rl = QHBoxLayout(rw)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(12)
        self.rect_preview = RectPreview()
        rl.addWidget(self.rect_preview)
        rv = QVBoxLayout()
        self.rect_label = _hint("")
        self.btn_pick = QPushButton("到畫面上框範圍…")
        rv.addWidget(self.rect_label)
        rv.addWidget(self.btn_pick, 0, Qt.AlignLeft)
        rv.addStretch(1)
        rl.addLayout(rv, 1)
        self.rect_row = rw
        self.step_out.body.addWidget(self.rect_row)
        self.save_log = QCheckBox("另外存成紀錄檔（logs 資料夾，每天一個檔，只存文字）")
        self.step_out.body.addWidget(self.save_log)
        right.addWidget(self.step_out)

        # 進階
        self.more_btn = QToolButton()
        self.more_btn.setObjectName("more")
        self.more_btn.setCheckable(True)
        self.more_btn.setText("▸ " + MORE_TEXT)
        right.addWidget(self.more_btn)
        self.more = QFrame()
        self.more.setObjectName("card")
        mv = QVBoxLayout(self.more)
        mv.setContentsMargins(14, 10, 14, 12)
        mv.setSpacing(6)
        self.stt_lang = QComboBox()
        for k, label in M.STT_LANGS:
            self.stt_lang.addItem(label, k)
        self.stt_row = _row("講的語言", self.stt_lang)
        mv.addWidget(self.stt_row)
        self.quiet = QDoubleSpinBox()
        self.quiet.setRange(0.3, 5.0)
        self.quiet.setSingleStep(0.1)
        self.quiet.setDecimals(1)
        self.quiet.setSuffix(" 秒")
        self.quiet_row = _row("停多久算一句", self.quiet, stretch=False)
        mv.addWidget(self.quiet_row)
        self.max_seg = QSpinBox()
        self.max_seg.setRange(3, 60)
        self.max_seg.setSuffix(" 秒")
        self.max_seg_row = _row("一句最長", self.max_seg, stretch=False)
        mv.addWidget(self.max_seg_row)
        self.seg_hint = _hint("講完停頓這麼久就送出一句；越短越快，但句子可能被切斷。一直講不停時，到「一句最長」也會切。")
        mv.addWidget(self.seg_hint)
        self.sub_screen = QComboBox()
        self.sub_screen.addItem("跟補充框同一個螢幕", -1)
        for i, name in enumerate(screens):
            self.sub_screen.addItem(name, i)
        self.sub_screen_row = _row("字幕在哪個螢幕", self.sub_screen)
        mv.addWidget(self.sub_screen_row)
        self.sub_lines = QSpinBox()
        self.sub_lines.setRange(1, 8)
        self.sub_lines.setSuffix(" 句")
        self.sub_lines_row = _row("字幕同時顯示", self.sub_lines, stretch=False)
        mv.addWidget(self.sub_lines_row)
        for w in (self.quiet, self.max_seg, self.sub_lines):
            w.setMinimumWidth(110)
        self.brain = QComboBox()
        self.brain.addItem("跟主程式一樣", "")
        for k, label in brains:
            if k != "demo":
                self.brain.addItem(label, k)
        self.brain_row = _row("用哪個大腦", self.brain)
        mv.addWidget(self.brain_row)
        mv.addWidget(_hint("隱私：聲音在本機轉成文字（選 Groq 才會送出聲音），文字送到這裡選的大腦；選雲端就會送到雲端。"
                           "研討會、機密會議建議選本機模型。紀錄檔只存在這台電腦。"))
        self.more.setVisible(False)
        right.addWidget(self.more)

        self.warn = QLabel("")
        self.warn.setObjectName("warn")
        self.warn.setWordWrap(True)
        right.addWidget(self.warn)
        right.addStretch(1)
        root.addLayout(right, 1)

        self._fill_sources()
        self.list.currentRowChanged.connect(self._load)
        self.list.itemChanged.connect(self._item_checked)
        self.btn_add.clicked.connect(self.add_mode)
        self.btn_copy.clicked.connect(self.copy_mode)
        self.btn_del.clicked.connect(self.delete_mode)
        self.btn_pick.clicked.connect(self.pick_rect)
        self.rect_preview.clicked.connect(self.pick_rect)
        self.more_btn.toggled.connect(self._toggle_more)
        self.source_kind.currentIndexChanged.connect(self._kind_clicked)
        for w in (self.name, self.hotkey):
            w.textChanged.connect(self._commit)
        self.target.currentTextChanged.connect(self._commit)
        self.instruction.textChanged.connect(self._commit)
        for w in (self.action, self.stt_lang, self.source, self.trigger, self.output, self.sub_screen, self.brain):
            w.currentIndexChanged.connect(self._commit)
        for w in (self.t_start, self.t_end):
            w.timeChanged.connect(self._commit)
        for w in (self.quiet, self.max_seg, self.sub_lines):
            w.valueChanged.connect(self._commit)
        for w in [self.enabled, self.save_log] + self.days:
            w.toggled.connect(self._commit)
        self._refresh_list(0)

    # ---- 清單
    @staticmethod
    def _item_text(m: M.Mode) -> str:
        tag = "（內建）" if m.builtin else ""
        return f"{ACTION_ICON.get(m.action, '•')} {m.name}{tag}\n{M.describe_trigger(m)}"

    def _refresh_list(self, select: int | None = None) -> None:
        self._loading = True
        cur = self.list.currentRow() if select is None else select
        self.list.clear()
        for m in self.modes:
            it = QListWidgetItem(self._item_text(m))
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if m.enabled else Qt.Unchecked)
            it.setToolTip(M.describe(m))
            self.list.addItem(it)
        self._loading = False
        self.list.setCurrentRow(max(0, min(cur, len(self.modes) - 1)))
        self._load(self.list.currentRow())

    def _item_checked(self, it: QListWidgetItem) -> None:
        if self._loading:
            return
        row = self.list.row(it)
        if 0 <= row < len(self.modes):
            self.modes[row].enabled = it.checkState() == Qt.Checked
            if row == self.list.currentRow():
                self._loading = True
                self.enabled.setChecked(self.modes[row].enabled)
                self._loading = False
                self._update_flow(self.modes[row])
            self._update_warn()

    def current(self) -> M.Mode | None:
        r = self.list.currentRow()
        return self.modes[r] if 0 <= r < len(self.modes) else None

    def add_mode(self) -> M.Mode | None:
        if len(self.modes) >= M.MAX_MODES:
            QMessageBox.information(self, "模式太多了", f"最多 {M.MAX_MODES} 個模式。")
            return None
        m = M.Mode(id=M.new_id(), name=M.unique_name("新模式", self.modes), action="custom", source="mic",
                   trigger="toggle", output="panel", stt_lang="zh",
                   instruction="把聽到的內容整理成一行重點")
        self.modes.append(m)
        self._refresh_list(len(self.modes) - 1)
        self.name.setFocus()
        self.name.selectAll()
        return m

    def copy_mode(self) -> M.Mode | None:
        src = self.current()
        if src is None or len(self.modes) >= M.MAX_MODES:
            return None
        d = src.to_dict()
        d.update(id=M.new_id(), builtin="", name=M.unique_name(src.name + " 複本", self.modes), hotkey="")
        if d["action"] == "cue":
            d.update(action="custom", trigger="hold", instruction="把聽到的內容整理成一行重點")
        m = M.from_dict(d)
        self.modes.append(m)
        self._refresh_list(len(self.modes) - 1)
        return m

    def delete_mode(self, confirm: bool = True) -> bool:
        m = self.current()
        if m is None or not m.deletable:
            return False
        if confirm and QMessageBox.question(self, "刪除模式", f"刪掉「{m.name}」？（紀錄檔會留著）") != QMessageBox.Yes:
            return False
        r = self.list.currentRow()
        del self.modes[r]
        self._refresh_list(max(0, r - 1))
        return True

    # ---- 聽哪裡
    def _fill_sources(self) -> None:
        self.source.blockSignals(True)
        self.source.clear()
        self.source.addItem("🎙 系統預設麥克風", ("mic", ""))
        for n in self.mics:
            self.source.addItem(f"🎙 {n}", ("mic", n))
        self.source.addItem("🔊 Windows 預設喇叭（正在播的聲音）", ("speaker", ""))
        for n in self.speakers:
            self.source.addItem(f"🔊 {n}", ("speaker", n))
        self.source.blockSignals(False)

    def _select_source(self, m: M.Mode) -> None:
        key = (m.source, m.device)
        for i in range(self.source.count()):
            if tuple(self.source.itemData(i)) == key:
                self.source.setCurrentIndex(i)
                return
        icon = "🔊" if m.source == "speaker" else "🎙"
        self.source.addItem(f"{icon} {m.device}（現在找不到）", key)
        self.source.setCurrentIndex(self.source.count() - 1)

    def source_choices(self) -> list[str]:
        """「用哪一個」下拉選單現在列得出來的項目（只列選到的那一類）。"""
        view = self.source.view()
        return [self.source.itemText(i) for i in range(self.source.count()) if not view.isRowHidden(i)]

    def _filter_sources(self, kind: str) -> None:
        view = self.source.view()
        for i in range(self.source.count()):
            view.setRowHidden(i, tuple(self.source.itemData(i))[0] != kind)

    def _kind_clicked(self, _i: int) -> None:
        if self._loading:
            return
        kind = self.source_kind.currentData()
        cur = self.source.currentData()
        if cur and tuple(cur)[0] == kind:
            return
        for i in range(self.source.count()):
            if tuple(self.source.itemData(i))[0] == kind:
                self.source.setCurrentIndex(i)      # 會觸發 _commit
                return

    # ---- 表單
    def _fill_actions(self, is_cue: bool) -> None:
        self.action.blockSignals(True)
        self.action.clear()
        if is_cue:
            self.action.addItem("🎯 在投影片上補充", "cue", "原本的 F8")
        else:
            self.action.addItem("🌐 翻譯", "translate", "翻成你選的語言")
            self.action.addItem("❓ 整理提問", "seminar", "問題、摘要、怎麼回答")
            self.action.addItem("✍️ 照我的指令", "custom", "自己寫要怎麼處理")
            self.action.addItem("📝 只記文字", "notes", "不問大腦，最快")
        self.action.blockSignals(False)

    def _load(self, row: int) -> None:
        m = self.modes[row] if 0 <= row < len(self.modes) else None
        if m is None:
            return
        self._loading = True
        self.enabled.setChecked(m.enabled)
        self.name.setText(m.name)
        is_cue = m.builtin == "cue"
        self._fill_actions(is_cue)
        self.action.setCurrentIndex(max(0, self.action.findData(m.action)))
        self.target.setCurrentText(m.target_lang)
        self.instruction.setPlainText(m.instruction)
        self.stt_lang.setCurrentIndex(max(0, self.stt_lang.findData(m.stt_lang)))
        self._select_source(m)
        self.trigger.setCurrentIndex(max(0, self.trigger.findData(m.trigger)))
        self.hotkey.setText(m.hotkey)
        self.t_start.setTime(QTime.fromString(m.start_time, "HH:mm"))
        self.t_end.setTime(QTime.fromString(m.end_time, "HH:mm"))
        for i, c in enumerate(self.days):
            c.setChecked(i in m.days)
        self.quiet.setValue(m.quiet_seconds)
        self.max_seg.setValue(int(m.max_segment_seconds))
        self.output.setCurrentIndex(max(0, self.output.findData(m.output)))
        self.sub_screen.setCurrentIndex(max(0, self.sub_screen.findData(m.subtitle_screen)))
        self.sub_lines.setValue(m.subtitle_lines)
        self.save_log.setChecked(m.save_log)
        self.brain.setCurrentIndex(max(0, self.brain.findData(m.brain)))
        self.btn_del.setEnabled(m.deletable)
        self.btn_del.setToolTip("內建模式不能刪，可以取消打勾停用" if not m.deletable else "")
        self._loading = False
        self._apply_visibility(m)
        self._update_warn()

    def _toggle_more(self, on: bool) -> None:
        self.more.setVisible(on)
        self.more_btn.setText(("▾ " if on else "▸ ") + MORE_TEXT)

    def _apply_visibility(self, m: M.Mode) -> None:
        is_cue = m.builtin == "cue"
        was, self._loading = self._loading, True
        self.source_kind.setCurrentIndex(self.source_kind.findData(m.source))
        self._loading = was
        self.source_kind.setItemEnabled(1, not is_cue)
        self._filter_sources(m.source)
        for i in range(self.trigger.count()):
            self.trigger.setItemEnabled(i, not is_cue or self.trigger.itemData(i) == "hold")
        self.target_row.setVisible(m.action == "translate")
        self.instruction_row.setVisible(m.action == "custom")
        self.cue_note.setVisible(is_cue)
        self.do_hint.setVisible(not is_cue)
        self.time_row.setVisible(m.trigger == "schedule")
        self.day_row.setVisible(m.trigger == "schedule")
        self.hotkey.setPlaceholderText(HOTKEY_PLACEHOLDER + ("；排時間的模式可以留空" if m.trigger == "schedule" else ""))
        self.step_out.setVisible(not is_cue)
        seminar = m.action == "seminar"
        for i in range(self.output.count()):
            self.output.setItemEnabled(i, not seminar or self.output.itemData(i) == "panel")
        sub = not is_cue and m.output == "subtitle" and not seminar
        self.rect_row.setVisible(sub)
        self.stt_row.setVisible(not is_cue)
        for w in (self.quiet_row, self.max_seg_row, self.seg_hint):
            w.setVisible(m.continuous)
        self.sub_screen_row.setVisible(sub)
        self.sub_lines_row.setVisible(sub)
        self.brain_row.setVisible(not is_cue and m.action != "notes")
        self.more_btn.setVisible(not is_cue)
        self.more.setVisible(not is_cue and self.more_btn.isChecked())
        x, y, w, h = m.subtitle_rect
        self.rect_preview.set_rect(m.subtitle_rect)
        self.rect_label.setText(f"字幕會出現在紅框的位置（從左邊 {x:.0%}、上面 {y:.0%} 開始，"
                                f"寬 {w:.0%}、高 {h:.0%}）。點小圖或下面的按鈕重新框。")
        hints = {
            "mic": "台下提問：最清楚是跟音控要一條線接 USB 音效卡；沒有的話放一支會議麥克風在台下。",
            "speaker": "只錄電腦播出來的聲音，不會錄你的麥克風。要先裝 soundcard（setup-again.bat 會問）。",
        }
        self.source_hint.setText("簡報補充只能用麥克風。" if is_cue else hints.get(m.source, ""))
        do_hints = {
            "translate": "講完一句、停一下就翻，大約比講者慢 2～5 秒。",
            "seminar": "每段話整理成「問題／摘要／可以怎麼回答」，是問題的會用紅框標出來。結果固定放在小窗。",
            "custom": "每聽完一句，就照你的指令交給大腦處理。",
            "notes": "只把聽到的話轉成文字，不送給大腦。",
        }
        self.do_hint.setText(do_hints.get(m.action, ""))
        self._update_flow(m)

    def _update_flow(self, m: M.Mode) -> None:
        dev = m.device or ("預設麥克風" if m.source == "mic" else "電腦聲音")
        src = ("聽 🎙 " if m.source == "mic" else "聽 🔊 ") + (dev if len(dev) <= 12 else dev[:11] + "…")
        hk = m.hotkey.upper() if m.hotkey else ""
        when = {"hold": f"✋ 按住 {hk or '熱鍵'}", "toggle": f"⏯ 按 {hk or '控制條「模式」'} 開關",
                "schedule": f"⏰ {m.start_time}～{m.end_time} 自動"}.get(m.trigger, "")
        do = {"cue": "🎯 在投影片上補充", "translate": f"🌐 翻成{m.target_lang}", "seminar": "❓ 整理提問",
              "custom": "✍️ 照你的指令", "notes": "📝 轉成文字"}.get(m.action, "")
        if m.builtin == "cue":
            out = "🖼 框在投影片上"
        elif m.action == "seminar" or m.output == "panel":
            out = "🪟 放小窗"
        else:
            out = "💬 疊成字幕"
        if m.save_log and m.builtin != "cue":
            out += "＋存紀錄"
        for c, text in zip(self.chips, (when, src, do, out)):
            c.setText(text)
        self.flow.setToolTip(M.describe(m))
        self.flow.setEnabled(m.enabled)

    def flow_text(self) -> str:
        """流程列上的字（測試用）。"""
        return " → ".join(c.text() for c in self.chips)

    def _commit(self, *_):
        if self._loading:
            return
        m = self.current()
        if m is None:
            return
        m.enabled = self.enabled.isChecked()
        m.name = self.name.text().strip()[:30] or m.name
        if self.action.currentData():
            m.action = self.action.currentData()
        m.target_lang = self.target.currentText().strip() or "繁體中文"
        m.instruction = self.instruction.toPlainText()[:1000]
        m.stt_lang = self.stt_lang.currentData() or "auto"
        data = self.source.currentData()
        if data:
            m.source, m.device = data[0], data[1]
        if m.builtin == "cue":
            m.source = "mic"
        m.trigger = self.trigger.currentData() or m.trigger
        m.hotkey = self.hotkey.text().strip().lower()
        m.start_time = self.t_start.time().toString("HH:mm")
        m.end_time = self.t_end.time().toString("HH:mm")
        m.days = [i for i, c in enumerate(self.days) if c.isChecked()]
        m.quiet_seconds = round(float(self.quiet.value()), 1)
        m.max_segment_seconds = float(self.max_seg.value())
        m.output = self.output.currentData() or m.output
        m.subtitle_screen = int(self.sub_screen.currentData())
        m.subtitle_lines = self.sub_lines.value()
        m.save_log = self.save_log.isChecked()
        m.brain = self.brain.currentData() or ""
        if m.builtin == "cue":
            m.action, m.trigger = "cue", "hold"
        r = self.list.currentRow()
        it = self.list.item(r)
        if it is not None:
            self._loading = True
            it.setText(self._item_text(m))
            it.setCheckState(Qt.Checked if m.enabled else Qt.Unchecked)
            it.setToolTip(M.describe(m))
            self._loading = False
        self._apply_visibility(m)
        self._update_warn()
        self.changed.emit()

    def _update_warn(self) -> None:
        fixed = {}
        for key, label in (("hotkey_dismiss", "「收起」"), ("hotkey_pin", "「留住」"),
                           ("hotkey_toggle_bar", "「隱藏控制條」"), ("hotkey_toggle_shot", "「截圖開關」"),
                           ("hotkey_meet_answer", "會議「錄問題」"), ("hotkey_meet_glossary", "「名詞小抄」"),
                           ("hotkey_cu", "computer-use")):
            v = (getattr(self.s, key, "") or "").strip()
            if v:
                fixed[label] = v
        msgs = M.hotkey_conflicts(self.modes, fixed)
        m = self.current()
        if m is not None and m.trigger == "schedule" and m.start_time == m.end_time:
            msgs.append("開始和結束時間一樣，排程不會啟動")
        if m is not None and m.trigger == "hold" and not m.hotkey:
            msgs.append("「按住才聽」要先設熱鍵")
        if m is not None and m.trigger == "toggle" and not m.hotkey:
            msgs.append("沒設熱鍵也可以，從控制條的「模式」按鈕開關")
        self.warn.setText("⚠ " + "；".join(msgs) if msgs else "")
        self.warn.setVisible(bool(msgs))

    # ---- 字幕範圍
    def pick_rect(self) -> None:
        m = self.current()
        if m is None:
            return
        idx = m.subtitle_screen
        geo = None
        if self.screen_geos:
            geo = self.screen_geos[idx] if 0 <= idx < len(self.screen_geos) else self.screen_geos[0]
        if geo is None:
            from PySide6.QtWidgets import QApplication
            scr = QApplication.primaryScreen()
            geo = scr.geometry() if scr else QRect(0, 0, 1920, 1080)
        picker = self.picker
        if picker is None:
            from .mode_controller import pick_region as picker
        win = self.window()
        win.hide() if win is not None and win is not self else None
        try:
            r = picker(geo, m.subtitle_rect)
        finally:
            if win is not None and win is not self:
                win.show()
        if r:
            m.subtitle_rect = M.from_dict({**m.to_dict(), "subtitle_rect": r}).subtitle_rect
            self._apply_visibility(m)
            self.changed.emit()

    # ---- 存檔
    def result(self) -> list[dict]:
        return [m.to_dict() for m in M.normalize([m.to_dict() for m in self.modes], self.s)]

    def cue_changes(self) -> tuple[str | None, str | None]:
        """內建簡報補充的熱鍵、麥克風在這頁被改了的話回傳新值（沒改是 None）。"""
        cue = next((m for m in self.modes if m.builtin == "cue"), None)
        if cue is None:
            return None, None
        hk = cue.hotkey if cue.hotkey != self.cue_initial[0] else None
        dev = cue.device if cue.device != self.cue_initial[1] else None
        return hk, dev
