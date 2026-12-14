"""會議模式（v0.8）：聽別人講話，兩個功能都只顯示在你自己的小窗（分享螢幕時別人看不到）。

1. 名詞小抄：打開後每隔十幾秒把電腦播出的聲音轉成文字，挑出新的專有名詞，各給一句白話解釋。
2. 回答問題：對方一開口按一下熱鍵開始錄，對方講完安靜幾秒就自動停（也可以再按一次提早停），
   接著給你一段可以直接講出口的回答。

只錄電腦喇叭播出的聲音，不錄你的麥克風。
"""
from __future__ import annotations

import logging
import re
import threading
import time

from PySide6.QtCore import QObject, QTimer, Signal

from . import loopback
from .brain import BrainRequest

log = logging.getLogger("voicecue")

NOT_SLIDE = "這次不是替投影片補充，也不要輸出 JSON 標頭或框的位置，直接照下面的格式回答。\n"


# ---------------------------------------------------------------- 提示詞與解析
def glossary_prompt(text: str, context: str, seen: list[str], hotwords: str = "", max_terms: int = 5) -> str:
    seen_txt = "、".join(seen[-60:]) or "（還沒有）"
    lines = [
        NOT_SLIDE,
        "使用者正在開會、聽別人報告。下面是剛剛這一小段的語音辨識文字，可能有錯字或同音字。",
        f"請挑出聽的人可能不懂的專有名詞、英文縮寫、技術術語、產品或機構名稱（最多 {max_terms} 個），"
        "每個用一句繁體中文白話解釋，30 字以內。",
        f"- 已經解釋過的不要再列：{seen_txt}",
        "- 辨識錯的字請猜正確寫法（尤其英文縮寫），猜不出來就不要列",
        "- 一般常用詞不用列；不確定意思的不要硬編",
        "- 都沒有就只回「（無）」",
        "格式：每行一個，「名詞｜解釋」，不要編號、不要其他說明。",
    ]
    if hotwords.strip():
        lines.append(f"使用者常用的專有名詞（可幫你辨認錯字）：{hotwords.strip()}")
    if context.strip():
        lines.append(f"\n前面的內容（只供參考，不用再挑）：\n{context.strip()[-600:]}")
    lines.append(f"\n剛剛的內容：\n{text.strip()}")
    return "\n".join(lines)


def answer_prompt(heard: str, context: str = "") -> str:
    lines = [
        NOT_SLIDE,
        "使用者正在開會。下面是別人剛剛說的話（語音辨識文字，可能有錯字或同音字）。請幫使用者準備怎麼回應。",
        "格式：",
        "問題：用一句話寫出對方問了什麼、或希望使用者回應什麼",
        "可以這樣回：2～4 句使用者能直接講出口的回答（第一人稱、口語、繁體中文）",
        "補充：1～2 點可以順便提的重點（可省略）",
        "規則：不確定的數字或事實不要編，改說「這部分我確認後再回覆您」。"
        "如果使用者有提供簡報內容，回答可以引用。對方沒有問問題的話，就整理對方的重點，並給一句可以接話的回應。",
    ]
    if context.strip():
        lines.append(f"\n會議前面的內容（只供參考）：\n{context.strip()[-800:]}")
    lines.append(f"\n別人剛剛說的話：\n{heard.strip()}")
    return "\n".join(lines)


_SPLIT = re.compile(r"\s*(?:｜|\||：|:|—|－| - )\s*")
_BULLET = re.compile(r"^\s*(?:[-*•·]+\s*|\d{1,2}(?:\.\s+|[、)）]\s*))")
_MARKS = re.compile(r"[*`]+")


def norm_term(term: str) -> str:
    return re.sub(r"[\s\-_.・·]", "", term).casefold()


def parse_glossary(text: str, seen: set[str], max_terms: int = 8) -> list[tuple[str, str]]:
    """把模型回的「名詞｜解釋」每行拆開；去掉已經看過的、太長的、格式不對的。"""
    out: list[tuple[str, str]] = []
    for raw in (text or "").splitlines():
        line = _BULLET.sub("", _MARKS.sub("", raw)).strip()
        if not line or "（無）" in line or line in ("無", "(無)"):
            continue
        parts = _SPLIT.split(line, maxsplit=1)
        if len(parts) != 2:
            continue
        term, desc = parts[0].strip("「」\"' "), parts[1].strip()
        key = norm_term(term)
        if not term or not desc or len(term) > 40 or key in seen:
            continue
        seen.add(key)
        out.append((term, desc[:120]))
        if len(out) >= max_terms:
            break
    return out


def ask_brain(brain, prompt: str, deck, cancel: threading.Event, on_text=None) -> str:
    """用現有的大腦問一段純文字。on_text 有給的話邊收邊回報。"""
    got: list[str] = []

    def ev(kind, data):
        if kind == "text" and isinstance(data, str):
            got.append(data)
            if on_text:
                on_text(data)
        elif kind == "error":
            raise RuntimeError(str(data))

    brain.generate(BrainRequest("（會議）", prompt_override=prompt, deck=deck), ev, cancel)
    return "".join(got).strip()


# ---------------------------------------------------------------- 控制
class MeetingController(QObject):
    """ctl 是主程式（App）：用它的語音辨識、大腦、設定和控制條。"""

    terms = Signal(list)            # [(名詞, 解釋)]
    status = Signal(str)
    answerText = Signal(int, str)   # (第幾次, 一段字)
    answerDone = Signal(int, str)   # (第幾次, 錯誤訊息或 "")
    heardText = Signal(int, str)    # 回答問題：聽到的原文
    autoStop = Signal(str)          # 對方講完了（從錄音執行緒丟回畫面執行緒）

    def __init__(self, ctl, panel_factory=None):
        super().__init__()
        self.ctl = ctl
        from .meeting_panel import MeetingPanel
        self.panel = (panel_factory or MeetingPanel)(self.ctl.s)
        self.glossary_cap: loopback.LoopbackCapture | None = None
        self.answer_cap: loopback.LoopbackCapture | None = None
        self.cursor = 0
        self.seen: set[str] = set()
        self.transcript: list[str] = []
        self._tick_busy = False
        self.answer_state = "idle"      # idle / recording / thinking
        self.answer_id = 0
        self._cancel = threading.Event()
        self._detector: loopback.SpeechEndDetector | None = None
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._clock = QTimer(self)
        self._clock.timeout.connect(self._show_clock)
        self.terms.connect(self._on_terms)
        self.status.connect(self.panel.set_status)
        self.answerText.connect(self._on_answer_text)
        self.answerDone.connect(self._on_answer_done)
        self.heardText.connect(self._on_heard)
        self.autoStop.connect(self._on_auto_stop)
        self.panel.glossaryToggled.connect(self.set_glossary)
        self.panel.answerRequested.connect(self.toggle_answer)
        self.panel.clearRequested.connect(self.clear)
        self.panel.closeRequested.connect(self.close)

    # ---- 共用
    @property
    def s(self):
        return self.ctl.s

    def brain(self):
        return self.ctl.make_brain(brain=self.s.meet_brain or None)

    def show_panel(self):
        self.panel.show_panel()

    def busy(self) -> bool:
        return self.glossary_on or self.answer_state != "idle"

    @property
    def glossary_on(self) -> bool:
        return self.glossary_cap is not None

    def context_text(self) -> str:
        return " ".join(self.transcript)[-800:]

    def transcribe(self, audio):
        stt = self.ctl.stt
        if stt is None or not self.ctl.stt_ready:
            raise RuntimeError("語音模型還在載入，請稍等")
        return stt.transcribe(audio)

    # ---- 名詞小抄
    def set_glossary(self, on: bool) -> None:
        if on == self.glossary_on:
            self.panel.set_glossary_on(on)
            return
        if on:
            cap = loopback.LoopbackCapture(self.s.meet_device, keep_seconds=120)
            try:
                cap.start()
            except Exception as e:
                self.panel.set_glossary_on(False)
                self.panel.set_status(str(e))
                self.show_panel()
                return
            self.glossary_cap = cap
            self.cursor = 0
            self._timer.start(int(self.s.meet_interval) * 1000)
            self.panel.set_glossary_on(True)
            self.panel.set_status(f"名詞小抄：開，每 {int(self.s.meet_interval)} 秒整理一次（聽：{cap.device or '預設喇叭'}）")
            self.show_panel()
            log.info("名詞小抄開始，裝置=%s", cap.device)
        else:
            self._timer.stop()
            cap, self.glossary_cap = self.glossary_cap, None
            if cap:
                cap.stop()
            self.panel.set_glossary_on(False)
            self.panel.set_status("名詞小抄：關")
            log.info("名詞小抄停止")
        self.ctl.bar.set_meeting(self.busy())

    def toggle_glossary(self) -> None:
        self.set_glossary(not self.glossary_on)

    def _tick(self) -> None:
        cap = self.glossary_cap
        if cap is None or self._tick_busy:
            return
        if cap.error:
            self.set_glossary(False)
            self.panel.set_status(cap.error)
            return
        audio, self.cursor = cap.read_since(self.cursor, overlap_seconds=1.0)
        if audio.size < 16000 * 2 or loopback.is_silent(audio):
            return
        self._tick_busy = True
        threading.Thread(target=self._glossary_work, args=(audio,), daemon=True).start()

    def _glossary_work(self, audio) -> None:
        t0 = time.perf_counter()
        try:
            text = self.transcribe(audio)
            if not text.strip():
                return
            ctx = self.context_text()
            self.transcript.append(text.strip())
            self.transcript = self.transcript[-40:]
            prompt = glossary_prompt(text, ctx, [t for t in self.panel.term_names()], self.s.hotwords)
            reply = ask_brain(self.brain(), prompt, None, threading.Event())
            items = parse_glossary(reply, self.seen)
            log.info("名詞小抄：%.1f 秒聲音 → %d 字 → %d 個名詞，%.1f 秒", audio.size / 16000, len(text),
                     len(items), time.perf_counter() - t0)
            if items:
                self.terms.emit(items)
        except Exception as e:
            log.exception("名詞小抄失敗")
            self.status.emit(f"名詞小抄這次失敗：{e}")
        finally:
            self._tick_busy = False

    def _on_terms(self, items) -> None:
        self.panel.add_terms(items)
        self.panel.set_status(f"名詞小抄：剛加了 {len(items)} 個（{time.strftime('%H:%M')}）")

    def clear(self) -> None:
        self.seen.clear()
        self.transcript.clear()
        self.panel.clear_terms()

    # ---- 回答問題
    def toggle_answer(self) -> None:
        if self.answer_state == "idle":
            self.start_answer()
        elif self.answer_state == "recording":
            self.finish_answer("你按了停止")
        else:
            self.panel.set_status("還在想上一題的回答，等一下再按")

    def start_answer(self) -> None:
        self._detector = loopback.SpeechEndDetector(float(self.s.meet_quiet_seconds),
                                                    float(self.s.meet_wait_seconds))

        def level(v):
            d = self._detector
            if d is not None and self.answer_state == "recording":
                r = d.feed(v)
                if r:
                    self._detector = None
                    self.autoStop.emit(r)

        cap = loopback.LoopbackCapture(self.s.meet_device, max_seconds=float(self.s.meet_max_seconds),
                                       on_level=level)
        try:
            cap.start()
        except Exception as e:
            self.panel.set_status(str(e))
            self.show_panel()
            return
        self.answer_cap = cap
        self.answer_state = "recording"
        self.answer_id += 1
        self.panel.show_recording()
        self.show_panel()
        self._clock.start(500)
        self.ctl.bar.set_meeting(True)
        log.info("回答問題：開始錄（%s）", cap.device)

    def _show_clock(self) -> None:
        cap = self.answer_cap
        if cap is None:
            self._clock.stop()
            return
        secs = cap.seconds()
        self.panel.set_recording_time(secs, float(self.s.meet_quiet_seconds))
        if secs >= float(self.s.meet_max_seconds):
            self.finish_answer("錄到上限")

    def _on_auto_stop(self, why: str) -> None:
        if self.answer_state != "recording":
            return
        if why == "nobody":
            self.cancel_answer(f"{int(self.s.meet_wait_seconds)} 秒都沒聽到有人講話，先停下來了")
        else:
            self.finish_answer("對方講完了")

    def cancel_answer(self, msg: str) -> None:
        self._clock.stop()
        cap, self.answer_cap = self.answer_cap, None
        if cap:
            cap.stop()
        self.answer_state = "idle"
        self.panel.show_answer_error(msg)
        self.ctl.bar.set_meeting(self.busy())

    def finish_answer(self, why: str) -> None:
        self._clock.stop()
        self._detector = None
        cap, self.answer_cap = self.answer_cap, None
        if cap is None:
            return
        audio = cap.stop()
        if cap.error:
            self.answer_state = "idle"
            self.panel.show_answer_error(cap.error)
            self.ctl.bar.set_meeting(self.busy())
            return
        if audio.size < 16000 or loopback.is_silent(audio):
            self.answer_state = "idle"
            self.panel.show_answer_error("沒錄到別人講話的聲音。請確認會議聲音是從這台電腦的喇叭或耳機播出來。")
            self.ctl.bar.set_meeting(self.busy())
            return
        self.answer_state = "thinking"
        rid = self.answer_id
        self._cancel = threading.Event()
        self.panel.show_thinking(why, audio.size / 16000)
        log.info("回答問題：%s，錄了 %.1f 秒", why, audio.size / 16000)
        threading.Thread(target=self._answer_work, args=(rid, audio, self._cancel), daemon=True).start()

    def _answer_work(self, rid: int, audio, cancel: threading.Event) -> None:
        t0 = time.perf_counter()
        try:
            heard = self.transcribe(audio)
            if not heard.strip():
                self.answerDone.emit(rid, "聽不出對方說了什麼")
                return
            self.heardText.emit(rid, heard)
            ask_brain(self.brain(), answer_prompt(heard, self.context_text()), self.ctl.deck, cancel,
                      on_text=lambda t: self.answerText.emit(rid, t))
            log.info("回答問題：完成，%.1f 秒", time.perf_counter() - t0)
            self.answerDone.emit(rid, "")
        except Exception as e:
            log.exception("回答問題失敗")
            self.answerDone.emit(rid, f"回答失敗：{e}")

    def _on_heard(self, rid: int, heard: str) -> None:
        if rid == self.answer_id:
            self.panel.set_heard(heard)

    def _on_answer_text(self, rid: int, text: str) -> None:
        if rid == self.answer_id:
            self.panel.append_answer(text)

    def _on_answer_done(self, rid: int, err: str) -> None:
        if rid != self.answer_id:
            return
        self.answer_state = "idle"
        if err:
            self.panel.show_answer_error(err)
        else:
            self.panel.answer_finished()
        self.ctl.bar.set_meeting(self.busy())

    # ---- 結束
    def close(self) -> None:
        self.stop_all()
        self.panel.hide_panel()

    def stop_all(self) -> None:
        if self.answer_state == "recording":
            self.cancel_answer("已停止")
        self._cancel.set()
        self.answer_state = "idle"
        if self.glossary_on:
            self.set_glossary(False)
        self.ctl.bar.set_meeting(False)
