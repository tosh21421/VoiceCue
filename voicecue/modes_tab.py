"""設定視窗的「模式」分頁（1.2.0）：左邊是模式清單，右邊編輯選到的那一個。

每個模式：名稱、要做什麼、聽哪裡、怎麼開關（熱鍵／排定時間）、結果放哪（小窗／字幕範圍）、要不要存紀錄。
"""
from __future__ import annotations

from PySide6.QtCore import QRect, Qt, QTime, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QFrame, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton,
                               QSpinBox, QTimeEdit, QVBoxLayout, QWidget)

from . import modes as M


def _hint(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("hint")
    lab.setWordWrap(True)
    return lab


class ModesTab(QWidget):
    changed = Signal()

    def __init__(self, settings, mics: list[str], speakers: list[str], screens: list[str], brains: list,
                 screen_geos: list | None = None, parent=None):
        super().__init__(parent)
        self.s = settings
        self.modes: list[M.Mode] = M.normalize(getattr(settings, "modes", []), settings)
        cue = next((m for m in self.modes if m.builtin == "cue"), None)
        self.cue_initial = (cue.hotkey, cue.device) if cue else ("", "")
        self.mics, self.speakers, self.screens = mics, speakers, screens
        self.screen_geos = screen_geos or []
        self._loading = False
        self.picker = None          # 測試時換成假的選範圍

        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 8, 4)
        root.setSpacing(10)
        intro = QFrame(); intro.setObjectName("card")
        iv = QVBoxLayout(intro); iv.setContentsMargins(16, 12, 16, 12); iv.setSpacing(4)
        t = QLabel("模式：聽 → 處理 → 顯示或記錄"); t.setObjectName("cardTitle")
        iv.addWidget(t)
        iv.addWidget(_hint("每個模式自己決定聽哪支麥克風（或電腦聲音）、怎麼開關、怎麼處理、結果放哪。"
                           "內建三個：簡報補充（原本的 F8）、翻譯、研討會；也可以自己新增。打勾的才會啟用。"))
        root.addWidget(intro)

        body = QHBoxLayout(); body.setSpacing(10)
        left = QFrame(); left.setObjectName("card")
        lv = QVBoxLayout(left); lv.setContentsMargins(10, 10, 10, 10); lv.setSpacing(6)
        self.list = QListWidget()
        self.list.setMinimumWidth(190)
        self.list.setWordWrap(True)
        lv.addWidget(self.list, 1)
        br = QHBoxLayout()
        self.btn_add = QPushButton("＋ 新增")
        self.btn_copy = QPushButton("複製")
        self.btn_del = QPushButton("刪除")
        for b in (self.btn_add, self.btn_copy, self.btn_del):
            br.addWidget(b)
        lv.addLayout(br)
        body.addWidget(left, 2)

        right = QFrame(); right.setObjectName("card")
        rv = QVBoxLayout(right); rv.setContentsMargins(16, 12, 16, 14); rv.setSpacing(6)
        self.edit_title = QLabel(""); self.edit_title.setObjectName("cardTitle")
        rv.addWidget(self.edit_title)
        f = QFormLayout(); f.setHorizontalSpacing(12); f.setVerticalSpacing(7)
        f.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        f.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        self.form = f
        rv.addLayout(f)

        self.enabled = QCheckBox("啟用這個模式")
        f.addRow("", self.enabled)
        self.name = QLineEdit(); self.name.setMaxLength(30); self.name.setPlaceholderText("例如：英文演講翻譯")
        f.addRow("名稱", self.name)

        self.action = QComboBox()
        for k, label in M.ACTIONS:
            self.action.addItem(label, k)
        f.addRow("要做什麼", self.action)
        self.target = QComboBox(); self.target.setEditable(True)
        for lang in M.TARGET_LANGS:
            self.target.addItem(lang)
        f.addRow("翻譯成", self.target)
        self.instruction = QPlainTextEdit(); self.instruction.setFixedHeight(64)
        self.instruction.setPlaceholderText("例如：把聽到的內容整理成會議紀錄的一行重點")
        f.addRow("給大腦的指令", self.instruction)
        self.stt_lang = QComboBox()
        for k, label in M.STT_LANGS:
            self.stt_lang.addItem(label, k)
        f.addRow("講的語言", self.stt_lang)

        self.source = QComboBox()
        f.addRow("聽哪裡", self.source)
        self.source_hint = _hint("")
        f.addRow("", self.source_hint)

        self.trigger = QComboBox()
        for k, label in M.TRIGGERS:
            self.trigger.addItem(label, k)
        f.addRow("怎麼開關", self.trigger)
        self.hotkey = QLineEdit(); self.hotkey.setPlaceholderText("例如 ctrl+alt+t；留空 = 只從控制條「模式」開關")
        f.addRow("熱鍵", self.hotkey)
        trow = QHBoxLayout()
        self.t_start = QTimeEdit(); self.t_start.setDisplayFormat("HH:mm")
        self.t_end = QTimeEdit(); self.t_end.setDisplayFormat("HH:mm")
        trow.addWidget(self.t_start); trow.addWidget(QLabel("到")); trow.addWidget(self.t_end); trow.addStretch(1)
        self.time_row = QWidget(); self.time_row.setLayout(trow); trow.setContentsMargins(0, 0, 0, 0)
        f.addRow("時間", self.time_row)
        drow = QHBoxLayout(); drow.setContentsMargins(0, 0, 0, 0); drow.setSpacing(2)
        self.days = []
        for i, ch in enumerate(M.WEEKDAYS):
            c = QCheckBox(ch)
            self.days.append(c)
            drow.addWidget(c)
        drow.addStretch(1)
        self.day_row = QWidget(); self.day_row.setLayout(drow)
        f.addRow("星期（都不勾＝每天）", self.day_row)
        self.quiet = QDoubleSpinBox(); self.quiet.setRange(0.3, 5.0); self.quiet.setSingleStep(0.1)
        self.quiet.setDecimals(1); self.quiet.setSuffix(" 秒")
        f.addRow("停頓多久算一句", self.quiet)
        self.max_seg = QSpinBox(); self.max_seg.setRange(3, 60); self.max_seg.setSuffix(" 秒")
        f.addRow("一句最長", self.max_seg)

        self.output = QComboBox()
        for k, label in M.OUTPUTS:
            self.output.addItem(label, k)
        f.addRow("結果放哪", self.output)
        rrow = QHBoxLayout(); rrow.setContentsMargins(0, 0, 0, 0)
        self.rect_label = QLabel("")
        self.btn_pick = QPushButton("在畫面上選範圍…")
        rrow.addWidget(self.rect_label, 1); rrow.addWidget(self.btn_pick)
        self.rect_row = QWidget(); self.rect_row.setLayout(rrow)
        f.addRow("字幕範圍", self.rect_row)
        self.sub_screen = QComboBox()
        self.sub_screen.addItem("跟補充框同一個螢幕", -1)
        for i, name in enumerate(screens):
            self.sub_screen.addItem(name, i)
        f.addRow("字幕在哪個螢幕", self.sub_screen)
        self.sub_lines = QSpinBox(); self.sub_lines.setRange(1, 8); self.sub_lines.setSuffix(" 句")
        f.addRow("同時顯示", self.sub_lines)
        self.save_log = QCheckBox("每一段都存成紀錄檔（logs 資料夾，每天一個檔，只存文字）")
        f.addRow("", self.save_log)
        self.brain = QComboBox()
        self.brain.addItem("跟主程式一樣", "")
        for k, label in brains:
            if k != "demo":
                self.brain.addItem(label, k)
        f.addRow("用哪個大腦", self.brain)
        self.cue_note = _hint("這是原本按住 F8 的簡報補充：處理方式和開關方式固定，結果畫在投影片上。"
                              "熱鍵和麥克風跟「控制條與熱鍵」「語音」分頁是同一個設定。")
        rv.addWidget(self.cue_note)
        self.warn = _hint("")
        self.warn.setStyleSheet("color: #b45309;")
        rv.addWidget(self.warn)
        rv.addStretch(1)
        body.addWidget(right, 5)
        root.addLayout(body, 1)
        root.addWidget(_hint("隱私：模式聽到的聲音在本機轉成文字（選 Groq 才會送出聲音），文字會送到你選的大腦；"
                             "選雲端就會送到雲端。研討會、機密會議建議改用本機模型。紀錄檔只存在這台電腦的 logs 資料夾。"))

        self._fill_sources()
        self.list.currentRowChanged.connect(self._load)
        self.list.itemChanged.connect(self._item_checked)
        self.btn_add.clicked.connect(self.add_mode)
        self.btn_copy.clicked.connect(self.copy_mode)
        self.btn_del.clicked.connect(self.delete_mode)
        self.btn_pick.clicked.connect(self.pick_rect)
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
    def _refresh_list(self, select: int | None = None) -> None:
        self._loading = True
        cur = self.list.currentRow() if select is None else select
        self.list.clear()
        for m in self.modes:
            tag = "（內建）" if m.builtin else ""
            it = QListWidgetItem(f"{m.name}{tag}\n{M.describe_trigger(m)}")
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
        self.source.addItem("🔊 電腦正在播的聲音（Windows 預設喇叭）", ("speaker", ""))
        for n in self.speakers:
            self.source.addItem(f"🔊 電腦聲音：{n}", ("speaker", n))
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

    # ---- 表單
    def _load(self, row: int) -> None:
        m = self.modes[row] if 0 <= row < len(self.modes) else None
        if m is None:
            return
        self._loading = True
        self.edit_title.setText(f"編輯：{m.name}")
        self.enabled.setChecked(m.enabled)
        self.name.setText(m.name)
        is_cue = m.builtin == "cue"
        self.action.blockSignals(True)
        self.action.clear()
        for k, label in M.ACTIONS:
            if k == "cue" and not is_cue:
                continue
            self.action.addItem(label, k)
        self.action.setCurrentIndex(max(0, self.action.findData(m.action)))
        self.action.blockSignals(False)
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

    def _row_visible(self, widget, on: bool) -> None:
        self.form.setRowVisible(widget, on)

    def _apply_visibility(self, m: M.Mode) -> None:
        is_cue = m.builtin == "cue"
        for w in (self.action, self.trigger):
            w.setEnabled(not is_cue)
        self._row_visible(self.target, m.action == "translate")
        self._row_visible(self.instruction, m.action == "custom")
        self._row_visible(self.stt_lang, not is_cue)
        self._row_visible(self.time_row, m.trigger == "schedule")
        self._row_visible(self.day_row, m.trigger == "schedule")
        self._row_visible(self.quiet, m.continuous)
        self._row_visible(self.max_seg, m.continuous)
        self._row_visible(self.output, not is_cue and m.action != "seminar")
        sub = not is_cue and m.output == "subtitle" and m.action != "seminar"
        for w in (self.rect_row, self.sub_screen, self.sub_lines):
            self._row_visible(w, sub)
        self._row_visible(self.save_log, not is_cue)
        self._row_visible(self.brain, not is_cue and m.action != "notes")
        self.cue_note.setVisible(is_cue)
        # 簡報補充只能用麥克風
        for i in range(self.source.count()):
            item = self.source.model().item(i)
            if item is not None:
                item.setEnabled(not (is_cue and self.source.itemData(i)[0] == "speaker"))
        x, y, w, h = m.subtitle_rect
        self.rect_label.setText(f"左 {x:.0%}、上 {y:.0%}、寬 {w:.0%}、高 {h:.0%}")
        hints = {
            "mic": "台下的提問：最清楚是跟音控要一條線接 USB 音效卡；也可以放一支會議麥克風。",
            "speaker": "會議軟體（Teams、Zoom）、影片、線上直播的聲音。不會錄你的麥克風。",
        }
        self.source_hint.setText("" if is_cue else hints.get(m.source, ""))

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
            it.setText(f"{m.name}{'（內建）' if m.builtin else ''}\n{M.describe_trigger(m)}")
            it.setCheckState(Qt.Checked if m.enabled else Qt.Unchecked)
            it.setToolTip(M.describe(m))
            self._loading = False
        self.edit_title.setText(f"編輯：{m.name}")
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
            msgs.append("「按住熱鍵」要先填熱鍵")
        self.warn.setText("⚠ " + "；".join(msgs) if msgs else "")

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
