"""設定視窗（繁體中文）。金鑰不寫進 settings.json，存在 Windows 憑證管理員。

「簡報與畫面」分頁：簡報檔可以直接拖進來；要搜尋的資料夾也可以拖進清單。
整個設定視窗都收拖放：拖檔案 → 填進簡報檔欄位；拖資料夾 → 加進資料夾清單。
"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QFormLayout,
                               QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QMessageBox, QPlainTextEdit,
                               QPushButton, QScrollArea, QSizePolicy, QSlider, QSpinBox, QStackedWidget, QTabWidget, QVBoxLayout, QWidget)

from . import config
from . import skills as skill_mod
from .controlbar import ControlBar
from .modelinfo import list_openai_models

DECK_FILTER = "簡報或文件 (*.pptx *.pdf *.docx);;PowerPoint (*.pptx);;PDF (*.pdf);;Word (*.docx)"
DECK_SUFFIXES = (".pptx", ".pdf", ".docx", ".ppt")


class PathEdit(QLineEdit):
    """可以把檔案從檔案總管拖進來的路徑欄位。"""
    pathDropped = Signal(str)

    def __init__(self, text: str = ""):
        super().__init__(text)
        self.setAcceptDrops(True)

    def _file(self, mime) -> str:
        for p in ControlBar.drop_paths(mime):
            if os.path.isfile(p) and os.path.splitext(p)[1].lower() in DECK_SUFFIXES:
                return p
        return ""

    def dragEnterEvent(self, e):  # noqa: N802
        if self._file(e.mimeData()):
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e):  # noqa: N802
        if self._file(e.mimeData()):
            e.acceptProposedAction()

    def dropEvent(self, e):  # noqa: N802
        p = self._file(e.mimeData())
        if p:
            e.acceptProposedAction()
            self.setText(p)
            self.pathDropped.emit(p)


class FolderList(QListWidget):
    """要搜尋的資料夾清單，可以把資料夾拖進來。"""

    def __init__(self, folders: list[str]):
        super().__init__()
        self.setAcceptDrops(True)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setMinimumHeight(90)
        self.setMaximumHeight(130)
        for f in folders:
            self.add_folder(f)

    def folders(self) -> list[str]:
        return [self.item(i).text() for i in range(self.count())]

    def add_folder(self, path: str) -> bool:
        path = os.path.normpath(path.strip().strip('"'))
        if not path or path in self.folders():
            return False
        self.addItem(path)
        return True

    def _dirs(self, mime) -> list[str]:
        return [p for p in ControlBar.drop_paths(mime) if os.path.isdir(p)]

    def dragEnterEvent(self, e):  # noqa: N802
        if self._dirs(e.mimeData()):
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e):  # noqa: N802
        if self._dirs(e.mimeData()):
            e.acceptProposedAction()

    def dropEvent(self, e):  # noqa: N802
        dirs = self._dirs(e.mimeData())
        if dirs:
            e.acceptProposedAction()
            for d in dirs:
                self.add_folder(d)

BRAINS = [("cli", "本機 Claude CLI（用你 Claude Code 的登入，不用金鑰）"),
          ("claude", "Claude API 金鑰（另外付費）"),
          ("openai", "OpenAI API 金鑰（雲端，另外付費）"),
          ("local", "本地模型（LM Studio 等，免上網）"),
          ("cli_custom", "其他 CLI，例如 copilot -p（純文字，未實測）"),
          ("demo", "示範模式（不連任何模型，測畫面用）")]
EFFORTS = [("low", "快（建議，約 5–10 秒）"), ("medium", "中"), ("high", "細（較慢）")]
STT_BACKENDS = [("local", "本機（faster-whisper，聲音不出電腦）"), ("groq", "Groq 雲端（借來的電腦沒顯卡時）")]
STT_MODELS = [("large-v3-turbo", "large-v3-turbo（準，1.62 GB）"), ("small", "small（輕，0.48 GB）")]
DEVICES = [("auto", "自動（有 NVIDIA 顯卡就用）"), ("cuda", "只用顯卡"), ("cpu", "只用 CPU")]
REPLY_STYLES = [("auto", "自動（看你說的話決定）"), ("bullets", "一律條列"), ("spoken", "一律口語")]
BRAIN_HINTS = {
    "cli": "在背景執行 claude -p，用你在 Claude Code 登入的帳號，不用另外付費或貼金鑰。",
    "claude": "直接連 Claude API，照用量另外付費。金鑰存在 Windows 憑證管理員，不寫進設定檔。",
    "openai": "連 OpenAI（或其他 OpenAI 相容的雲端服務），照用量另外付費。金鑰存在 Windows 憑證管理員。computer-use 模式不支援。",
    "local": "連你電腦上的模型伺服器（LM Studio、Ollama 等），完全不出你的電腦。",
    "cli_custom": "呼叫其他指令列程式，例如 copilot -p。只送文字，未實測。",
    "demo": "不連任何模型，只回固定的示範文字，用來測灰框和位置。",
}
NOTE_LIMIT = 300
SHOT_FRAMES = [("talk", "按住 F8 時顯示（剛打開截圖時閃 2 秒）"), ("always", "截圖打開時一直顯示"), ("off", "不顯示")]

ACCENT = "#E8251A"
STYLE_TEMPLATE = """
QDialog {{ background: #f3f4f6; }}
QDialog, QDialog QWidget {{ font-family: "Microsoft JhengHei UI", "Noto Sans CJK TC", sans-serif; font-size: 10pt; color: #1f2937; }}
QTabWidget::pane {{ border: none; top: -1px; }}
QTabBar::tab {{ background: transparent; color: #6b7280; padding: 8px 18px; margin: 0 4px 6px 0;
               border-radius: 8px; font-weight: 600; }}
QTabBar::tab:hover {{ color: #111827; background: #e5e7eb; }}
QTabBar::tab:selected {{ background: #ffffff; color: {ACCENT}; }}
QFrame#card {{ background: #ffffff; border: 1px solid #e5e7eb; border-radius: 10px; }}
QLabel#cardTitle {{ font-size: 11pt; font-weight: 700; color: #111827; }}
QLabel#hint {{ color: #6b7280; font-size: 9pt; }}
QLabel#counter {{ color: #9ca3af; font-size: 9pt; }}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QListWidget {{
    background: #ffffff; border: 1px solid #d1d5db; border-radius: 6px; padding: 5px 8px;
    selection-background-color: #fde2e0; selection-color: #111827; }}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{ min-height: 22px; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QPlainTextEdit:focus, QListWidget:focus {{ border: 1px solid {ACCENT}; }}
QScrollArea#page, QWidget#pageBody {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #d1d5db; border-radius: 4px; min-height: 30px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox::down-arrow {{ image: url("{ARROW_DOWN}"); width: 10px; height: 6px; margin-right: 8px; }}
QSpinBox, QDoubleSpinBox {{ padding-right: 24px; }}
QSpinBox::up-button, QDoubleSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::down-button {{ subcontrol-origin: border; width: 22px; border: none;
                                              border-left: 1px solid #e5e7eb; background: #f9fafb; }}
QSpinBox::up-button, QDoubleSpinBox::up-button {{ subcontrol-position: top right; border-top-right-radius: 6px; }}
QSpinBox::down-button, QDoubleSpinBox::down-button {{ subcontrol-position: bottom right; border-bottom-right-radius: 6px; }}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover, QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{ background: #f3f4f6; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: url("{ARROW_UP}"); width: 8px; height: 5px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: url("{ARROW_DOWN}"); width: 8px; height: 5px; }}
QLabel#example {{ background: #f9fafb; border: 1px solid #eef0f2; border-radius: 6px; padding: 8px 10px;
                  color: #374151; font-size: 9pt; }}
QListWidget::item {{ padding: 4px 2px; }}
QCheckBox {{ spacing: 8px; }}
QPushButton {{ background: #ffffff; border: 1px solid #d1d5db; border-radius: 6px; padding: 6px 16px; }}
QPushButton:hover {{ background: #f3f4f6; }}
QPushButton#primary {{ background: {ACCENT}; color: #ffffff; border: none; font-weight: 700; padding: 7px 26px; }}
QPushButton#primary:hover {{ background: #c81e14; }}
QPushButton#subtle {{ background: transparent; border: none; color: #6b7280; padding: 6px 4px; }}
QPushButton#subtle:hover {{ color: {ACCENT}; }}
"""


def _combo(items, current):
    c = QComboBox()
    for key, label in items:
        c.addItem(label, key)
    i = c.findData(current)
    c.setCurrentIndex(i if i >= 0 else 0)
    return c


def _arrow_files() -> tuple[str, str]:
    """下拉選單和數字框的小箭頭：第一次開設定時畫成小圖檔（放在暫存資料夾）。"""
    import tempfile
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QColor, QImage, QPainter, QPolygonF
    d = os.path.join(tempfile.gettempdir(), "voicecue-ui")
    os.makedirs(d, exist_ok=True)
    paths = []
    for name, pts in (("up", [(1, 9), (10, 2), (19, 9)]), ("down", [(1, 3), (10, 10), (19, 3)])):
        path = os.path.join(d, f"arrow-{name}.png")
        if not os.path.exists(path):
            img = QImage(20, 12, QImage.Format_ARGB32)
            img.fill(0)
            p = QPainter(img)
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#6b7280"))
            p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))
            p.end()
            img.save(path)
        paths.append(path.replace("\\", "/"))
    return paths[0], paths[1]


def build_style() -> str:
    up, down = _arrow_files()
    return STYLE_TEMPLATE.format(ACCENT=ACCENT, ARROW_UP=up, ARROW_DOWN=down)


def _hint(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("hint")
    lab.setWordWrap(True)
    return lab


def _esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _card(title: str, hint: str = "") -> tuple[QFrame, QFormLayout]:
    """一張白色圓角卡片：粗體標題、灰色說明，下面接表單。"""
    card = QFrame()
    card.setObjectName("card")
    v = QVBoxLayout(card)
    v.setContentsMargins(16, 12, 16, 14)
    v.setSpacing(6)
    t = QLabel(title)
    t.setObjectName("cardTitle")
    v.addWidget(t)
    if hint:
        v.addWidget(_hint(hint))
    form = QFormLayout()
    form.setHorizontalSpacing(14)
    form.setVerticalSpacing(8)
    form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
    form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
    v.addLayout(form)
    return card, form


def _page(*cards: QWidget) -> QScrollArea:
    """一個分頁：卡片由上往下排，內容太長時可以捲動，不會擠在一起。"""
    w = QWidget()
    w.setObjectName("pageBody")
    v = QVBoxLayout(w)
    v.setContentsMargins(4, 4, 8, 4)
    v.setSpacing(10)
    for c in cards:
        v.addWidget(c)
    v.addStretch(1)
    area = QScrollArea()
    area.setObjectName("page")
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    area.setWidget(w)
    return area


def _secret_field(name: str) -> QLineEdit:
    e = QLineEdit()
    e.setEchoMode(QLineEdit.Password)
    e.setPlaceholderText("已存一把（留空表示不改）" if config.get_secret(name) else "貼上金鑰")
    return e


class SettingsDialog(QDialog):
    def __init__(self, settings: config.Settings, screens: list[str], mics: list[str], parent=None,
                 skills_dir=None):
        super().__init__(parent)
        self.s = settings
        self.skills_dir = skills_dir or skill_mod.SKILLS_DIR
        self.setWindowTitle("講了就幫你 — 設定")
        self.setMinimumSize(640, 560)
        self.resize(860, 760)
        self.setAcceptDrops(True)
        self.setStyleSheet(build_style())
        tabs = QTabWidget()
        tabs.setDocumentMode(True)
        self.tabs = tabs

        # ---- 大腦：只顯示目前選的那一種的欄位
        who, f = _card("誰來寫補充")
        self.brain = _combo(BRAINS, settings.brain)
        f.addRow(self.brain)
        self.brain_hint = _hint("")
        f.addRow(self.brain_hint)

        self.brain_pages = QStackedWidget()
        cli, f = _card("本機 Claude CLI")
        self.cli_command = QLineEdit(settings.cli_command)
        self.cli_command.setPlaceholderText("claude（找不到時填完整路徑，例如 C:\\Users\\你\\.local\\bin\\claude.exe）")
        f.addRow("CLI 指令", self.cli_command)
        self.cli_model = QLineEdit(settings.cli_model)
        self.cli_model.setPlaceholderText("留空 = 用 Claude Code 自己的預設")
        f.addRow("CLI 模型", self.cli_model)
        self.cli_timeout = QSpinBox(); self.cli_timeout.setRange(10, 90)
        self.cli_timeout.setValue(int(settings.cli_timeout_seconds)); self.cli_timeout.setSuffix(" 秒")
        f.addRow("最久等多久", self.cli_timeout)
        f.addRow(_hint("要不要附螢幕截圖，在「簡報與畫面」分頁設定（所有大腦共用）。"))

        api, f = _card("Claude API 金鑰")
        self.claude_key = _secret_field("claude")
        f.addRow("金鑰", self.claude_key)
        self.claude_model = QLineEdit(settings.claude_model)
        f.addRow("模型", self.claude_model)

        oai, f = _card("OpenAI API 金鑰", "也可以改網址接其他 OpenAI 相容的雲端服務。")
        self.openai_key = _secret_field("openai")
        f.addRow("金鑰", self.openai_key)
        self.openai_model = QComboBox()
        self.openai_model.setEditable(True)
        self.openai_model.setInsertPolicy(QComboBox.NoInsert)
        if settings.openai_model:
            self.openai_model.addItem(settings.openai_model)
        self.openai_model.setCurrentText(settings.openai_model)
        self.openai_model.lineEdit().setPlaceholderText("按右邊「讀取模型清單」，或直接打模型名稱")
        self.openai_list_btn = QPushButton("讀取模型清單")
        self.openai_list_btn.clicked.connect(self._load_openai_models)
        row = QHBoxLayout(); row.addWidget(self.openai_model, 1); row.addWidget(self.openai_list_btn)
        f.addRow("模型", row)
        self.openai_url = QLineEdit(settings.openai_url)
        f.addRow("網址", self.openai_url)
        self.openai_vision = QCheckBox("這個模型看得懂圖片（會附上螢幕截圖）")
        self.openai_vision.setChecked(bool(settings.openai_vision))
        f.addRow("", self.openai_vision)
        self.openai_status = _hint("")
        f.addRow(self.openai_status)

        local, f = _card("本地模型", "OpenAI 相容網址，例如 LM Studio 的 http://127.0.0.1:1234/v1")
        self.local_url = QLineEdit(settings.local_url)
        f.addRow("網址", self.local_url)
        self.local_model = QLineEdit(settings.local_model)
        self.local_model.setPlaceholderText("留空 = 伺服器預設模型")
        f.addRow("模型名稱", self.local_model)
        self.local_key = _secret_field("local")
        f.addRow("金鑰（多半不用）", self.local_key)
        self.local_vision = QCheckBox("這個模型看得懂圖片（會附上螢幕截圖）")
        self.local_vision.setChecked(bool(settings.local_vision))
        f.addRow("", self.local_vision)

        custom, f = _card("其他 CLI", "可用 {prompt}、{prompt_file}、{image_file}；都沒寫時提示文字從標準輸入送進去。")
        self.cli_custom = QLineEdit(settings.cli_custom_command)
        self.cli_custom.setPlaceholderText("例如 copilot -p {prompt_file}")
        self.cli_custom.setToolTip("可用 {prompt}、{prompt_file}、{image_file}；都沒寫時提示文字從標準輸入送進去。")
        f.addRow("指令", self.cli_custom)

        demo, f = _card("示範模式")
        f.addRow(_hint("不需要設定。按住 F8 說「右上角」之類的話，就會在那裡顯示示範文字。"))
        self._brain_index = {}
        for key, card in (("cli", cli), ("claude", api), ("openai", oai), ("local", local), ("cli_custom", custom), ("demo", demo)):
            self._brain_index[key] = self.brain_pages.addWidget(card)

        common, f = _card("共同設定")
        self.effort = _combo(EFFORTS, settings.claude_effort)
        f.addRow("思考深度", self.effort)
        self.timeout = QSpinBox(); self.timeout.setRange(8, 60); self.timeout.setValue(int(settings.timeout_seconds))
        self.timeout.setSuffix(" 秒")
        f.addRow("最久等多久", self.timeout)
        f.addRow(_hint("思考深度用在 Claude API 和本機 CLI；「最久等多久」用在 API、本地模型和示範模式（CLI 看上面自己的設定）。"))
        self.brain.currentIndexChanged.connect(self._brain_changed)
        self._brain_changed()
        tabs.addTab(_page(who, self.brain_pages, common), "大腦")

        # ---- 簡報與畫面
        deck, f = _card("簡報檔", ".pptx 最準（框會對齊那一塊圖文）；PDF、Word 只讀文字。"
                                  "Google 簡報：檔案 → 下載 → .pptx 或 PDF。沒有簡報檔也能用，但要打開下面的「附上螢幕截圖」，只靠截圖判斷。")
        row = QHBoxLayout()
        self.pptx = PathEdit(settings.pptx_path)
        self.pptx.setPlaceholderText("把 .pptx／.pdf／.docx 拖到這裡，或按「選檔…」")
        pick = QPushButton("選檔…")
        pick.clicked.connect(self._pick_pptx)
        row.addWidget(self.pptx, 1); row.addWidget(pick)
        f.addRow(row)

        kb, f = _card("要搜尋的資料夾", "說「幫我在資料夾內搜尋相關內容」只查資料夾；"
                                       "「…沒有再去網路上找」先查資料夾、再上網；說資料夾名稱就只查那一個。")
        self.kb_list = FolderList(settings.kb_folders)
        self.kb_list.setToolTip("說「幫我在資料夾內搜尋相關內容」時會查這些資料夾。可以把資料夾拖進來。")
        kb_btns = QVBoxLayout()
        add = QPushButton("加資料夾…"); add.clicked.connect(self._add_folder)
        rm = QPushButton("移除"); rm.clicked.connect(self._remove_folders)
        kb_btns.addWidget(add); kb_btns.addWidget(rm); kb_btns.addStretch(1)
        kb_row = QHBoxLayout(); kb_row.addWidget(self.kb_list, 1); kb_row.addLayout(kb_btns)
        f.addRow(kb_row)
        self.kb_always = QCheckBox("每次都順便查資料夾（不用特別說）")
        self.kb_always.setChecked(bool(settings.kb_always))
        f.addRow(self.kb_always)
        self.kb_rescan = QSpinBox(); self.kb_rescan.setRange(0, 240); self.kb_rescan.setSuffix(" 分鐘")
        self.kb_rescan.setSpecialValueText("不自動看")
        self.kb_rescan.setValue(int(getattr(settings, "kb_rescan_minutes", 5)))
        self.kb_rescan.setToolTip("只比檔名、大小和修改時間；有新增或改過的檔才重讀那些檔。")
        f.addRow("每隔多久看一次有沒有改過的檔", self.kb_rescan)
        self.kb_summary = QCheckBox("AI 一句話摘要：請目前的大腦替每個檔寫一句話（問「資料夾裡有什麼」時更準，也搜得到）")
        self.kb_summary.setChecked(bool(getattr(settings, "kb_summary_enabled", True)))
        f.addRow(self.kb_summary)
        f.addRow(_hint("用雲端大腦時，每個檔開頭約 1200 字會送到那家服務；資料夾有機密資料，建議改用本機模型或關掉這個。"
                       "第一次送出前會先問你。只補新增或改過的檔；摘要存在程式資料夾的 .kb-cache。"))
        self.allow_web = QCheckBox("允許上網找（說「…沒有再去網路上找」時；只有 Claude 能上網）")
        self.allow_web.setChecked(bool(settings.allow_web))
        f.addRow(self.allow_web)
        self.web_timeout = QSpinBox(); self.web_timeout.setRange(30, 180); self.web_timeout.setSuffix(" 秒")
        self.web_timeout.setValue(int(settings.web_timeout_seconds))
        f.addRow("上網時最久等多久", self.web_timeout)

        scr, f = _card("投影畫面")
        self.screen = QComboBox()
        for i, name in enumerate(screens):
            self.screen.addItem(f"{i + 1}. {name}", i)
        self.screen.setCurrentIndex(min(int(settings.screen_index), max(0, len(screens) - 1)))
        f.addRow("投影在哪個螢幕", self.screen)
        self.auto_hide = QSpinBox(); self.auto_hide.setRange(0, 300); self.auto_hide.setSuffix(" 秒")
        self.auto_hide.setValue(int(settings.auto_hide_seconds))
        self.auto_hide.setSpecialValueText("不自動收")
        f.addRow("補充寫完後自動收起", self.auto_hide)
        shot, f = _card("螢幕截圖", "預設關。開：按 F8 時截投影螢幕整個畫面一起送給大腦，貼成圖片的表格、圖表也看得懂，框也比較準；"
                                   "但那個螢幕上的通知、聊天視窗也會一起送出。"
                                   "關：只送簡報文字、資料夾段落和你說的話，講的時候記得說頁碼。")
        self.send_screenshot = QCheckBox("附上螢幕截圖（所有大腦共用；控制條「截圖」鈕或熱鍵也能切換）")
        self.send_screenshot.setChecked(bool(settings.send_screenshot))
        f.addRow("", self.send_screenshot)
        self.shot_frame = _combo(SHOT_FRAMES, settings.shot_frame)
        f.addRow("提示框", self.shot_frame)
        f.addRow(_hint("提示框是投影螢幕邊緣的一圈紅色細框，觀眾也看得到；Windows 上不會被截進送出的截圖裡。"
                       "本地模型另外要勾「這個模型看得懂圖片」才會送截圖。"))
        self.deck_tab = _page(deck, scr, shot, kb)
        tabs.addTab(self.deck_tab, "簡報與畫面")

        # ---- 回覆風格
        st, f = _card("回覆風格", "不管這裡選什麼，你在話裡直接說「用口語」或「條列給我」，都會照你說的。")
        self.reply_style = _combo(REPLY_STYLES, settings.reply_style)
        f.addRow("平常用", self.reply_style)
        f.addRow(_hint("自動：說「總結」「口語」「講一下」「在講什麼」就用一兩段話；"
                       "說「條列」「幾點」「重點整理」就條列；其他時候條列。"))
        note, f = _card("自訂說話方式", "寫一次，之後每次補充都會照這個口吻（像給大腦的小技能）。"
                                       f"最多 {NOTE_LIMIT} 字，太長會拖慢回覆。")
        self.style_note = QPlainTextEdit(settings.style_note)
        self.style_note.setPlaceholderText("例如：語氣輕鬆一點，像跟同事解釋；數字保留單位；先講結論再講原因。")
        self.style_note.setFixedHeight(96)
        f.addRow(self.style_note)
        self.note_counter = QLabel()
        self.note_counter.setObjectName("counter")
        self.note_counter.setAlignment(Qt.AlignRight)
        f.addRow(self.note_counter)
        self.style_note.textChanged.connect(self._note_changed)
        self._note_changed()
        ex, f = _card("兩種風格長怎樣")
        for title, text in (("條列", "<b>系統架構</b><br>• 感測節點每 5 分鐘回傳一次<br>• 閘道器先存再上傳"),
                            ("口語", "<b>系統架構</b><br>這頁在講資料怎麼流動。每個感測節點每五分鐘回傳一次，"
                                     "閘道器會先存起來再統一上傳，所以斷線也不會掉資料。")):
            lab = QLabel(text)
            lab.setObjectName("example")
            lab.setWordWrap(True)
            lab.setTextFormat(Qt.RichText)
            f.addRow(title, lab)
        sk, f = _card("技能", "技能是放在程式資料夾 skills 裡的說明檔（格式跟 Claude Code 的 SKILL.md 一樣）。"
                              "說出技能的觸發詞就套用這一次；說「不用技能」就不套。"
                              "別人給的技能可以按「匯入技能」複製進來，或把整個資料夾加到下面的「其他技能資料夾」直接讀。")
        self.default_skill = QComboBox()
        f.addRow("平常套用", self.default_skill)
        self.skill_info = QLabel()
        self.skill_info.setObjectName("example")
        self.skill_info.setWordWrap(True)
        self.skill_info.setTextFormat(Qt.RichText)
        f.addRow(self.skill_info)
        row = QHBoxLayout()
        open_btn = QPushButton("開啟技能資料夾")
        open_btn.clicked.connect(self._open_skills)
        reload_btn = QPushButton("重新讀取")
        reload_btn.clicked.connect(lambda: self._load_skills(self.default_skill.currentData()))
        imp_dir = QPushButton("匯入技能資料夾…")
        imp_dir.setToolTip("選一個有 SKILL.md 的資料夾，或裝了好幾個技能的資料夾。只複製 .md 檔進 skills。")
        imp_dir.clicked.connect(self._import_skill_dir)
        imp_file = QPushButton("匯入 zip／md…")
        imp_file.setToolTip("選一個 .zip（裡面有 SKILL.md）或一份 .md。只複製 .md 檔進 skills。")
        imp_file.clicked.connect(self._import_skill_file)
        row.addWidget(open_btn); row.addWidget(reload_btn); row.addWidget(imp_dir); row.addWidget(imp_file); row.addStretch(1)
        f.addRow(row)
        self.skill_dirs = FolderList(getattr(settings, "skill_dirs", []) or [])
        self.skill_dirs.setMinimumHeight(60)
        self.skill_dirs.setToolTip("例如團隊共用的技能資料夾，或 Claude Code 的技能資料夾。程式直接讀，不搬檔；可以把資料夾拖進來。")
        sd_btns = QVBoxLayout()
        sd_add = QPushButton("加資料夾…"); sd_add.clicked.connect(self._add_skill_dir)
        sd_rm = QPushButton("移除"); sd_rm.clicked.connect(self._remove_skill_dirs)
        sd_btns.addWidget(sd_add); sd_btns.addWidget(sd_rm); sd_btns.addStretch(1)
        sd_row = QHBoxLayout(); sd_row.addWidget(self.skill_dirs, 1); sd_row.addLayout(sd_btns)
        f.addRow("其他技能資料夾", sd_row)
        self._load_skills(settings.default_skill)
        self.style_tab = _page(st, sk, note, ex)
        tabs.addTab(self.style_tab, "風格與技能")

        # ---- 語音
        stt, f = _card("語音轉文字")
        self.stt_backend = _combo(STT_BACKENDS, settings.stt_backend)
        f.addRow("用哪個", self.stt_backend)
        self.stt_model = _combo(STT_MODELS, settings.stt_model)
        f.addRow("本機模型", self.stt_model)
        self.stt_device = _combo(DEVICES, settings.stt_device)
        f.addRow("運算裝置", self.stt_device)
        self.groq_key = _secret_field("groq")
        f.addRow("Groq 金鑰", self.groq_key)
        mic, f = _card("麥克風與專有名詞", "專有名詞填常聽錯的術語，用逗號分隔，例如 FPGA, API。")
        self.mic = QComboBox()
        self.mic.addItem("系統預設麥克風", "")
        for m in mics:
            self.mic.addItem(m, m)
        i = self.mic.findData(settings.mic_device)
        self.mic.setCurrentIndex(i if i >= 0 else 0)
        f.addRow("麥克風", self.mic)
        self.hotwords = QLineEdit(settings.hotwords)
        f.addRow("專有名詞", self.hotwords)
        self.auto_hotwords = QCheckBox("自動加入簡報上的英文術語和短標題")
        self.auto_hotwords.setChecked(bool(settings.auto_hotwords))
        f.addRow("", self.auto_hotwords)
        tabs.addTab(_page(stt, mic), "語音")

        # ---- 熱鍵
        hk, f = _card("熱鍵", "寫法例：f8、shift+f9、ctrl+shift+up。改完要重開程式才生效。"
                              "避開 F5（開始放映）、F11（瀏覽器全螢幕）、F12。")
        self.hk = {}
        for key, label in (("hotkey_talk", "按住說話"), ("hotkey_dismiss", "收起補充框"),
                           ("hotkey_pin", "留住／取消留住"), ("hotkey_more_transparent", "框更透明"),
                           ("hotkey_less_transparent", "框更不透明"), ("hotkey_toggle_bar", "隱藏／叫回控制條"),
                           ("hotkey_toggle_shot", "附上螢幕截圖 開／關")):
            e = QLineEdit(getattr(settings, key))
            self.hk[key] = e
            f.addRow(label, e)
        bar, f = _card("控制條", "這裡調的是右下角那條控制條本身，跟補充框的透明度分開。"
                                 "按控制條上的「隱藏」可以整條藏起來，用下面「隱藏／叫回控制條」的熱鍵或工作列右下角的圖示叫回來。")
        self.bar_transparency = QSlider(Qt.Horizontal)
        self.bar_transparency.setRange(0, config.BAR_TRANSPARENCY_MAX)
        self.bar_transparency.setSingleStep(5)
        self.bar_transparency.setPageStep(10)
        self.bar_transparency.setValue(config.clamp_bar_transparency(settings.bar_transparency))
        self.bar_value = QLabel()
        self.bar_value.setFixedWidth(44)
        self.bar_transparency.valueChanged.connect(lambda v: self.bar_value.setText(f"{v}%"))
        self.bar_value.setText(f"{self.bar_transparency.value()}%")
        brow = QHBoxLayout(); brow.addWidget(self.bar_transparency, 1); brow.addWidget(self.bar_value)
        f.addRow("控制條透明度", brow)
        self.bar_hidden_start = QCheckBox("開程式時先把控制條藏起來（用熱鍵或工作列圖示叫出）")
        self.bar_hidden_start.setChecked(bool(settings.bar_start_hidden))
        f.addRow("", self.bar_hidden_start)
        tabs.addTab(_page(bar, hk), "控制條與熱鍵")

        # ---- computer-use：預設關
        cu, f = _card("computer-use 模式", "讓 Claude 看你的螢幕、動滑鼠鍵盤幫你操作，例如整理 Excel 的數字並畫圖。")
        self.cu_enabled = QCheckBox("打開 computer-use 模式")
        self.cu_enabled.setChecked(bool(settings.cu_enabled))
        f.addRow("", self.cu_enabled)
        f.addRow(_hint("打開後，按住 F8 說「幫我整理／幫我畫圖／幫我操作…」這類話，會先列出步驟，"
                       "你按「開始」才會動手。其他話照常補充。"))
        self.cu_screen = QComboBox()
        self.cu_screen.addItem("跟「投影在哪個螢幕」同一個", -1)
        for i, name in enumerate(screens):
            self.cu_screen.addItem(f"{i + 1}. {name}", i)
        j = self.cu_screen.findData(int(settings.cu_screen))
        self.cu_screen.setCurrentIndex(j if j >= 0 else 0)
        f.addRow("操作哪個螢幕", self.cu_screen)
        self.cu_steps = QSpinBox(); self.cu_steps.setRange(5, 200); self.cu_steps.setValue(int(settings.cu_max_steps))
        self.cu_steps.setSuffix(" 個動作")
        f.addRow("最多做幾個動作", self.cu_steps)
        self.cu_minutes = QSpinBox(); self.cu_minutes.setRange(1, 60)
        self.cu_minutes.setValue(int(settings.cu_max_minutes)); self.cu_minutes.setSuffix(" 分鐘")
        f.addRow("最久做多久", self.cu_minutes)
        self.cu_hotkey = QLineEdit(settings.hotkey_cu)
        self.cu_hotkey.setPlaceholderText("留空 = 不用；例如 ctrl+alt+f8")
        f.addRow("「下一句交給它」熱鍵", self.cu_hotkey)
        f.addRow(_hint("按一下這個熱鍵，下一句一定交給 computer-use（不用說「幫我」）。改了要重開程式。"))
        self.cu_excel = QCheckBox("Excel 用內建介面直接改（比點滑鼠快很多）")
        self.cu_excel.setChecked(bool(settings.cu_excel))
        f.addRow("", self.cu_excel)
        from .cu_excel import pywin32_available
        f.addRow(_hint("Excel 加速：" + ("已安裝。" if pywin32_available() else
                       "沒安裝。要用的話，打開 computer-use 後執行 setup-again.bat，它會先問你要不要裝（pywin32，約 7 MB）。")))
        safe, f = _card("要先知道的事")
        f.addRow(_hint("・要用 Claude：大腦選「本機 Claude CLI」或「Claude API 金鑰」。OpenAI 和本地模型不支援。\n"
                       "・隱私：每做一步都會截這個螢幕送給 Claude（Anthropic 的伺服器）。螢幕上有機密就先關掉。\n"
                       "・花費與時間：一件事通常要幾十次來回、幾分鐘；用 API 金鑰會照用量計費。\n"
                       "・停止：F9、控制條的「停止動手」、或把滑鼠甩到螢幕左上角。\n"
                       "・Excel：用內建介面改的東西不能按 Ctrl+Z 復原，所以第一次修改前會先備份原檔到 cu-backups。"
                       "它不會幫你存檔，做完請自己檢查再存。\n"
                       "・不會做的事：寄信、付款、刪檔、輸入密碼、改系統設定、安裝軟體。"))
        tabs.addTab(_page(cu, safe), "computer-use")

        # ---- 會議（v0.8）
        meet, f = _card("會議小抄", "聽電腦播出的聲音（Teams、Meet、影片裡別人講的話），結果只顯示在你自己的小窗。"
                                     "控制條按「會議」打開。不會錄你的麥克風。")
        self.meet_device = QComboBox()
        self.meet_device.addItem("Windows 預設的喇叭／耳機", "")
        from .loopback import status_text as loop_status, list_output_devices
        for name in list_output_devices():
            self.meet_device.addItem(name, name)
        j = self.meet_device.findData(settings.meet_device)
        if j < 0 and settings.meet_device:
            self.meet_device.addItem(settings.meet_device + "（現在找不到）", settings.meet_device)
            j = self.meet_device.count() - 1
        self.meet_device.setCurrentIndex(max(0, j))
        f.addRow("聽哪個喇叭", self.meet_device)
        self.meet_brain = QComboBox()
        self.meet_brain.addItem("跟主程式一樣", "")
        for key, label in BRAINS:
            if key != "demo":
                self.meet_brain.addItem(label, key)
        j = self.meet_brain.findData(settings.meet_brain)
        self.meet_brain.setCurrentIndex(max(0, j))
        f.addRow("用哪個大腦", self.meet_brain)
        f.addRow(_hint("名詞小抄每十幾秒就問一次大腦。選本機模型就不花錢，別人講的話也不會送出這台電腦。"))
        self.meet_interval = QSpinBox(); self.meet_interval.setRange(8, 60)
        self.meet_interval.setValue(int(settings.meet_interval)); self.meet_interval.setSuffix(" 秒")
        f.addRow("名詞小抄每幾秒整理一次", self.meet_interval)
        self.meet_quiet = QDoubleSpinBox(); self.meet_quiet.setRange(1.0, 10.0); self.meet_quiet.setSingleStep(0.5)
        self.meet_quiet.setDecimals(1)
        self.meet_quiet.setValue(float(settings.meet_quiet_seconds)); self.meet_quiet.setSuffix(" 秒")
        f.addRow("對方安靜幾秒算講完", self.meet_quiet)
        self.meet_wait = QSpinBox(); self.meet_wait.setRange(5, 120)
        self.meet_wait.setValue(int(settings.meet_wait_seconds)); self.meet_wait.setSuffix(" 秒")
        f.addRow("按了之後多久沒人講話就放棄", self.meet_wait)
        self.meet_hide = QCheckBox("分享螢幕、錄影、截圖時看不到小窗（只有你看得到）")
        self.meet_hide.setChecked(bool(settings.meet_hide_from_share))
        f.addRow("", self.meet_hide)
        f.addRow(_hint("小窗標題列的「截圖」按鈕也能切換，按了馬上生效。"))
        self.meet_hk_answer = QLineEdit(settings.hotkey_meet_answer)
        self.meet_hk_answer.setPlaceholderText("留空 = 不用")
        f.addRow("「錄問題」熱鍵", self.meet_hk_answer)
        self.meet_hk_gloss = QLineEdit(settings.hotkey_meet_glossary)
        self.meet_hk_gloss.setPlaceholderText("留空 = 不用")
        f.addRow("「名詞小抄 開／關」熱鍵", self.meet_hk_gloss)
        f.addRow(_hint("熱鍵改了要重開程式。"))
        f.addRow(_hint("錄電腦聲音的套件：" + loop_status()))
        how, f = _card("怎麼用、要先知道的事")
        f.addRow(_hint("・名詞小抄：按小窗的「名詞小抄」或熱鍵。打開後一直聽，每隔幾秒列出新的專有名詞和一句解釋，"
                       "大約晚講者 20～30 秒。\n"
                       "・回答問題：對方一開口就按「錄問題」或熱鍵；對方講完安靜幾秒會自動停，也可以再按一次提早停。"
                       "接著會寫出「對方問什麼」和「可以這樣回」。\n"
                       "・隱私：別人講的話會轉成文字送到你選的大腦。用 Claude 或 OpenAI 會送到雲端；機密會議請改用本機模型，"
                       "也請先確認公司規定允許。\n"
                       "・分享螢幕：小窗預設不會出現在分享的畫面裡（Windows 10 2004 以後）。"
                       "保險起見，第一次用時請找同事確認看不到。"))
        tabs.addTab(_page(meet, how), "會議")

        # ---- 模式（1.2.0）：放在第二個分頁
        from .modes_tab import ModesTab
        app = QApplication.instance()
        geos = [sc.geometry() for sc in app.screens()] if app is not None else []
        self.modes_tab = ModesTab(settings, mics, list_output_devices(), screens, BRAINS, geos)
        modes_area = QScrollArea()
        modes_area.setObjectName("page")
        modes_area.setWidgetResizable(True)
        modes_area.setFrameShape(QFrame.NoFrame)
        modes_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.modes_tab.setObjectName("pageBody")
        modes_area.setWidget(self.modes_tab)
        tabs.insertTab(1, modes_area, "模式")

        clear = QPushButton("清除所有已存金鑰")
        clear.setObjectName("subtle")
        clear.clicked.connect(self._clear_keys)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        save = QPushButton("儲存")
        save.setObjectName("primary")
        save.setDefault(True)
        save.clicked.connect(self._save)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)
        lay.addWidget(tabs, 1)
        bottom = QHBoxLayout()
        bottom.addWidget(clear); bottom.addStretch(1); bottom.addWidget(cancel); bottom.addWidget(save)
        lay.addLayout(bottom)

    def select_tab(self, name: str) -> bool:
        for i in range(self.tabs.count()):
            if self.tabs.tabText(i) == name:
                self.tabs.setCurrentIndex(i)
                return True
        return False

    def _brain_changed(self, *_):
        key = self.brain.currentData()
        self.brain_hint.setText(BRAIN_HINTS.get(key, ""))
        cur = self._brain_index.get(key, 0)
        self.brain_pages.setCurrentIndex(cur)
        for i in range(self.brain_pages.count()):   # 只讓目前那張卡片佔高度，其他的不撐開
            pol = QSizePolicy.Preferred if i == cur else QSizePolicy.Ignored
            self.brain_pages.widget(i).setSizePolicy(QSizePolicy.Preferred, pol)
        self.brain_pages.adjustSize()

    def _note_changed(self):
        n = len(self.style_note.toPlainText())
        self.note_counter.setText(f"{n} / {NOTE_LIMIT} 字" + ("（超過的部分不會送出）" if n > NOTE_LIMIT else ""))

    def _pick_pptx(self):
        start = os.path.dirname(self.pptx.text()) if self.pptx.text() else ""
        path, _ = QFileDialog.getOpenFileName(self, "選擇簡報檔", start, DECK_FILTER)
        if path:
            self.pptx.setText(os.path.normpath(path))

    def _add_folder(self):
        path = QFileDialog.getExistingDirectory(self, "選擇要搜尋的資料夾")
        if path:
            self.kb_list.add_folder(path)

    def _remove_folders(self):
        for it in self.kb_list.selectedItems():
            self.kb_list.takeItem(self.kb_list.row(it))

    # 拖到設定視窗任何地方：檔案 → 簡報檔欄位；資料夾 → 資料夾清單
    def dragEnterEvent(self, e):  # noqa: N802
        if ControlBar.drop_paths(e.mimeData()):
            e.acceptProposedAction()
        else:
            e.ignore()

    def dropEvent(self, e):  # noqa: N802
        self.accept_paths(ControlBar.drop_paths(e.mimeData()))
        e.acceptProposedAction()

    def accept_paths(self, paths: list[str]) -> None:
        for p in paths:
            if os.path.isdir(p):
                self.kb_list.add_folder(p)
            elif os.path.splitext(p)[1].lower() in DECK_SUFFIXES:
                self.pptx.setText(p)
        self.tabs.setCurrentWidget(self.deck_tab)

    def _load_openai_models(self):
        """用剛貼的（或已存的）金鑰問 /models，填進下拉選單。只送金鑰，不送任何內容。"""
        key = self.openai_key.text().strip() or config.get_secret("openai")
        if not key:
            self.openai_status.setText("先貼上金鑰再讀取。")
            return
        self.openai_status.setText("讀取中…")
        QApplication.processEvents()
        try:
            names = list_openai_models(self.openai_url.text().strip() or "https://api.openai.com/v1", key)
        except Exception as e:
            self.openai_status.setText(f"讀不到清單：{e}")
            return
        cur = self.openai_model.currentText()
        self.openai_model.clear()
        self.openai_model.addItems(names)
        self.openai_model.setCurrentText(cur or (names[0] if names else ""))
        self.openai_status.setText(f"找到 {len(names)} 個模型。選一個再按儲存。")

    def _clear_keys(self):
        config.clear_all_secrets()
        for e in (self.claude_key, self.groq_key, self.local_key, self.openai_key):
            e.clear(); e.setPlaceholderText("貼上金鑰")
        QMessageBox.information(self, "已清除", "已刪除這台電腦上存的所有金鑰。")

    def _load_skills(self, keep: str = "") -> None:
        extra = self.skill_dirs.folders() if hasattr(self, "skill_dirs") else []
        found, problems = skill_mod.load_skills(self.skills_dir, extra)
        self.skills = found
        self.default_skill.clear()
        self.default_skill.addItem("（不用，只在說出觸發詞時套用）", "")
        for sk in found:
            self.default_skill.addItem(sk.name, sk.name)
        if keep and self.default_skill.findData(keep) < 0:
            self.default_skill.addItem(f"{keep}（找不到這個技能）", keep)
        i = self.default_skill.findData(keep)
        self.default_skill.setCurrentIndex(i if i >= 0 else 0)
        if found:
            rows = []
            for sk in found:
                trig = "、".join(f"「{t}」" for t in sk.triggers[:4])
                desc = f"：{sk.description}" if sk.description else ""
                if sk.source and os.path.normpath(sk.source) != os.path.normpath(str(self.skills_dir)):
                    desc += f"（來自 {os.path.basename(sk.source.rstrip(os.sep)) or sk.source}）"
                rows.append(f"<b>{_esc(sk.name)}</b>{_esc(desc)}<br><span style='color:#666'>說 {_esc(trig)}</span>")
            text = "<br>".join(rows)
        else:
            text = "skills 資料夾裡還沒有技能。按「開啟技能資料夾」，照裡面的 README 寫一份。"
        if problems:
            text += "<br><span style='color:#b3261e'>讀不了：" + _esc("；".join(problems)) + "</span>"
        self.skill_info.setText(text)

    def _add_skill_dir(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "選擇技能資料夾")
        if path and self.skill_dirs.add_folder(path):
            self._load_skills(self.default_skill.currentData())

    def _remove_skill_dirs(self) -> None:
        for it in self.skill_dirs.selectedItems():
            self.skill_dirs.takeItem(self.skill_dirs.row(it))
        self._load_skills(self.default_skill.currentData())

    def _import_skill_dir(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "選擇要匯入的技能資料夾")
        if path:
            self.import_skill_from(path)

    def _import_skill_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "選擇要匯入的技能", "", "技能 (*.zip *.md)")
        if path:
            self.import_skill_from(path)

    def import_skill_from(self, path: str, quiet: bool = False) -> tuple[list, list]:
        names, problems = skill_mod.import_skills(path, self.skills_dir)
        self._load_skills(self.default_skill.currentData())
        self.last_import = (names, problems)
        if not quiet:
            msg = ("匯入了：" + "、".join(names)) if names else "沒有匯入任何技能。"
            if problems:
                msg += "\n\n" + "\n".join(problems)
            msg += "\n\n只複製了 .md 檔；技能裡的程式或指令檔不會複製，也不會執行。"
            QMessageBox.information(self, "匯入技能", msg)
        return names, problems

    def _open_skills(self) -> None:
        os.makedirs(self.skills_dir, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.skills_dir)))

    def _save(self):
        s = self.s
        s.brain = self.brain.currentData()
        s.claude_model = self.claude_model.text().strip() or "claude-opus-5-5"
        s.claude_effort = self.effort.currentData()
        s.local_url = self.local_url.text().strip()
        s.local_model = self.local_model.text().strip()
        s.local_vision = self.local_vision.isChecked()
        s.openai_url = self.openai_url.text().strip() or "https://api.openai.com/v1"
        s.openai_model = self.openai_model.currentText().strip()
        s.openai_vision = self.openai_vision.isChecked()
        s.timeout_seconds = self.timeout.value()
        s.cli_command = self.cli_command.text().strip().strip('"') or "claude"
        s.cli_model = self.cli_model.text().strip()
        s.send_screenshot = self.send_screenshot.isChecked()
        s.shot_frame = self.shot_frame.currentData()
        s.cli_custom_command = self.cli_custom.text().strip()
        s.cli_timeout_seconds = self.cli_timeout.value()
        s.pptx_path = self.pptx.text().strip().strip('"')
        s.kb_folders = self.kb_list.folders()
        s.kb_always = self.kb_always.isChecked()
        s.kb_rescan_minutes = self.kb_rescan.value()
        s.kb_summary_enabled = self.kb_summary.isChecked()
        s.allow_web = self.allow_web.isChecked()
        s.web_timeout_seconds = self.web_timeout.value()
        s.screen_index = self.screen.currentData() or 0
        s.auto_hide_seconds = self.auto_hide.value()
        s.stt_backend = self.stt_backend.currentData()
        s.stt_model = self.stt_model.currentData()
        s.stt_device = self.stt_device.currentData()
        s.mic_device = self.mic.currentData() or ""
        s.hotwords = self.hotwords.text().strip()
        s.auto_hotwords = self.auto_hotwords.isChecked()
        s.reply_style = self.reply_style.currentData()
        s.style_note = self.style_note.toPlainText().strip()[:NOTE_LIMIT]
        s.default_skill = self.default_skill.currentData() or ""
        s.skill_dirs = self.skill_dirs.folders()
        s.bar_transparency = self.bar_transparency.value()
        s.bar_start_hidden = self.bar_hidden_start.isChecked()
        s.cu_enabled = self.cu_enabled.isChecked()
        s.cu_screen = int(self.cu_screen.currentData())
        s.cu_max_steps = self.cu_steps.value()
        s.cu_max_minutes = self.cu_minutes.value()
        s.cu_excel = self.cu_excel.isChecked()
        s.hotkey_cu = self.cu_hotkey.text().strip().lower()
        s.meet_device = self.meet_device.currentData() or ""
        s.meet_brain = self.meet_brain.currentData() or ""
        s.meet_interval = self.meet_interval.value()
        s.meet_quiet_seconds = float(self.meet_quiet.value())
        s.meet_wait_seconds = self.meet_wait.value()
        s.meet_hide_from_share = self.meet_hide.isChecked()
        s.hotkey_meet_answer = self.meet_hk_answer.text().strip().lower()
        s.hotkey_meet_glossary = self.meet_hk_gloss.text().strip().lower()
        for key, e in self.hk.items():
            if e.text().strip():
                setattr(s, key, e.text().strip().lower())
        # 模式：內建簡報補充的熱鍵、麥克風在「模式」分頁改的話，以那邊為準
        hk, dev = self.modes_tab.cue_changes()
        if hk:
            s.hotkey_talk = hk
        if dev is not None:
            s.mic_device = dev
        s.modes = self.modes_tab.result()
        s.sync_modes()
        stored_ok = True
        for name, e in (("claude", self.claude_key), ("groq", self.groq_key), ("local", self.local_key),
                        ("openai", self.openai_key)):
            if e.text().strip():
                stored_ok &= config.set_secret(name, e.text())
        s.save()
        if not stored_ok:
            QMessageBox.warning(self, "金鑰只在這次有效",
                                "這台電腦的憑證管理員無法使用，金鑰只會保留到關閉程式為止。")
        self.accept()
