"""自訂模式（1.2.0）：每個模式都是「聽 → 處理 → 顯示或記錄」。

一個模式決定四件事：
1. 聽哪裡（source + device）：某支麥克風／USB 音效卡（mic），或電腦正在播的聲音（speaker，loopback）
2. 怎麼開關（trigger）：按住熱鍵（hold）、按一下開再按一下關（toggle）、排定時間自動開關（schedule）
3. 怎麼處理（action）：簡報補充（cue，就是原本的 F8）、翻譯（translate）、研討會提問（seminar）、
   只記逐字稿（notes）、照你寫的指令（custom）
4. 結果放哪（output）：自己的小窗（panel），或疊在畫面上你選的範圍、像字幕一樣（subtitle）；
   另外可以每段都存成紀錄檔（save_log）

這個檔只有純邏輯（不碰 Qt、不碰音效卡），方便測試。真正開麥克風、排程、畫面在 mode_controller.py。
"""
from __future__ import annotations

import re
import time
import uuid
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from pathlib import Path

ACTIONS = [
    ("cue", "簡報補充（按住說話，在投影片上補充）"),
    ("translate", "翻譯（聽到什麼就翻成你指定的語言）"),
    ("seminar", "研討會提問（抓出問題、摘要、可以回答的重點）"),
    ("notes", "只記逐字稿（不問大腦）"),
    ("custom", "照我寫的指令處理"),
]
SOURCES = [("mic", "麥克風／音效卡"), ("speaker", "電腦正在播的聲音")]
TRIGGERS = [
    ("hold", "按住熱鍵時聽，放開才處理"),
    ("toggle", "按一下開始一直聽，再按一下停"),
    ("schedule", "排定時間自動開關（熱鍵也能手動開關）"),
]
OUTPUTS = [("panel", "我自己的小窗"), ("subtitle", "疊在畫面上我選的範圍（像字幕）")]
STT_LANGS = [("auto", "自動偵測"), ("zh", "中文"), ("en", "英文"), ("ja", "日文"), ("ko", "韓文"),
             ("de", "德文"), ("fr", "法文"), ("es", "西班牙文")]
TARGET_LANGS = ["繁體中文", "English", "日本語", "한국어", "简体中文", "Deutsch", "Français", "Español"]
WEEKDAYS = "一二三四五六日"     # datetime.weekday()：0 = 星期一

BUILTIN_IDS = ("cue", "translate", "seminar")
MAX_MODES = 20


@dataclass
class Mode:
    id: str = ""
    name: str = ""
    builtin: str = ""               # cue / translate / seminar；自己新增的是空字串
    enabled: bool = True
    action: str = "custom"
    source: str = "mic"             # mic / speaker
    device: str = ""                # 空字串 = Windows 預設的那一支
    trigger: str = "toggle"         # hold / toggle / schedule
    hotkey: str = ""
    start_time: str = "09:00"       # schedule 用，HH:MM
    end_time: str = "10:00"
    days: list = field(default_factory=list)   # 0～6（星期一～日）；空 = 每天
    stt_lang: str = "zh"            # 語音辨識的語言：auto = 自動偵測
    target_lang: str = "繁體中文"   # 翻譯成什麼
    instruction: str = ""           # custom：給大腦的指令
    output: str = "panel"           # panel / subtitle
    subtitle_rect: list = field(default_factory=lambda: [0.1, 0.72, 0.8, 0.22])  # 0～1 的比例：x, y, w, h
    subtitle_screen: int = -1       # -1 = 跟「顯示補充的螢幕」一樣
    subtitle_lines: int = 3         # 字幕最多同時顯示幾句
    save_log: bool = False
    brain: str = ""                 # 空字串 = 跟主程式一樣
    quiet_seconds: float = 0.8      # 停頓多久算一句講完（持續聽的時候用來切段）
    max_segment_seconds: float = 8.0  # 一段最長幾秒（一直講不停也會切）

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def deletable(self) -> bool:
        return not self.builtin

    @property
    def continuous(self) -> bool:
        return self.trigger in ("toggle", "schedule")


_FIELDS = {f.name for f in fields(Mode)}
_ACTION_KEYS = {k for k, _ in ACTIONS}
_SOURCE_KEYS = {k for k, _ in SOURCES}
_TRIGGER_KEYS = {k for k, _ in TRIGGERS}
_OUTPUT_KEYS = {k for k, _ in OUTPUTS}
_TIME = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def new_id() -> str:
    return "m" + uuid.uuid4().hex[:8]


def builtin_mode(kind: str, settings=None) -> Mode:
    if kind == "cue":
        return Mode(id="cue", name="簡報補充", builtin="cue", action="cue", source="mic",
                    device=getattr(settings, "mic_device", "") or "", trigger="hold",
                    hotkey=getattr(settings, "hotkey_talk", "f8") or "f8", stt_lang="zh", output="subtitle")
    if kind == "translate":
        return Mode(id="translate", name="翻譯", builtin="translate", action="translate", source="speaker",
                    trigger="toggle", hotkey="ctrl+alt+t", stt_lang="auto", target_lang="繁體中文",
                    output="subtitle", save_log=False, quiet_seconds=0.7, max_segment_seconds=8.0)
    if kind == "seminar":
        return Mode(id="seminar", name="研討會", builtin="seminar", action="seminar", source="mic",
                    trigger="toggle", hotkey="ctrl+alt+s", stt_lang="zh", output="panel", save_log=True,
                    quiet_seconds=1.2, max_segment_seconds=20.0)
    raise ValueError(kind)


def default_modes(settings=None) -> list[Mode]:
    return [builtin_mode(k, settings) for k in BUILTIN_IDS]


def _num(v, default: float, lo: float, hi: float) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        x = default
    return max(lo, min(hi, x))


def clean_time(text, default: str) -> str:
    m = _TIME.match(str(text or "").strip())
    if not m:
        return default
    return f"{int(m.group(1)):02d}:{m.group(2)}"


def from_dict(d: dict) -> Mode:
    m = Mode(**{k: v for k, v in (d or {}).items() if k in _FIELDS})
    m.id = str(m.id or new_id())
    m.name = str(m.name or "").strip()[:30] or "新模式"
    if m.action not in _ACTION_KEYS:
        m.action = "custom"
    if m.source not in _SOURCE_KEYS:
        m.source = "mic"
    if m.trigger not in _TRIGGER_KEYS:
        m.trigger = "toggle"
    if m.output not in _OUTPUT_KEYS:
        m.output = "panel"
    m.hotkey = str(m.hotkey or "").strip().lower()
    m.device = str(m.device or "")
    m.start_time = clean_time(m.start_time, "09:00")
    m.end_time = clean_time(m.end_time, "10:00")
    if not isinstance(m.days, list):
        m.days = []
    m.days = sorted({int(x) for x in m.days if str(x).lstrip("-").isdigit() and 0 <= int(x) <= 6})
    r = m.subtitle_rect if isinstance(m.subtitle_rect, list) and len(m.subtitle_rect) == 4 else [0.1, 0.72, 0.8, 0.22]
    x, y = _num(r[0], 0.1, 0, 0.95), _num(r[1], 0.72, 0, 0.95)
    w, h = _num(r[2], 0.8, 0.05, 1 - x), _num(r[3], 0.22, 0.05, 1 - y)
    m.subtitle_rect = [round(x, 4), round(y, 4), round(w, 4), round(h, 4)]
    m.subtitle_screen = int(_num(m.subtitle_screen, -1, -1, 9))
    m.subtitle_lines = int(_num(m.subtitle_lines, 3, 1, 8))
    m.quiet_seconds = round(_num(m.quiet_seconds, 0.8, 0.3, 5.0), 2)
    m.max_segment_seconds = round(_num(m.max_segment_seconds, 8.0, 3.0, 60.0), 1)
    m.instruction = str(m.instruction or "")[:1000]
    m.target_lang = str(m.target_lang or "繁體中文").strip()[:30] or "繁體中文"
    if m.stt_lang not in {k for k, _ in STT_LANGS}:
        m.stt_lang = "auto"
    m.enabled = bool(m.enabled)
    m.save_log = bool(m.save_log)
    # 內建「簡報補充」的處理方式和開關方式固定（它就是原本的 F8）；收音只能是麥克風
    if m.builtin == "cue":
        m.action, m.trigger, m.source = "cue", "hold", "mic"
    elif m.builtin not in BUILTIN_IDS:
        m.builtin = ""
    # 只有內建的簡報補充能用 cue（它要畫灰框、讀投影片）；自己新增的改成自訂指令
    if m.action == "cue" and m.builtin != "cue":
        m.action = "custom"
    return m


def normalize(items, settings=None) -> list[Mode]:
    """讀設定裡的 modes：格式不對的修好、內建的少了就補回來、id 重複的換掉。"""
    out: list[Mode] = []
    seen: set[str] = set()
    for d in items if isinstance(items, list) else []:
        if isinstance(d, Mode):
            d = d.to_dict()
        if not isinstance(d, dict):
            continue
        m = from_dict(d)
        if m.builtin:
            if m.builtin in {x.builtin for x in out}:
                continue
            m.id = m.builtin
        if m.id in seen:
            m.id = new_id()
        seen.add(m.id)
        out.append(m)
        if len(out) >= MAX_MODES:
            break
    have = {m.builtin for m in out}
    for i, k in enumerate(BUILTIN_IDS):
        if k not in have:
            out.insert(min(i, len(out)), builtin_mode(k, settings))
    return out


def unique_name(name: str, modes: list[Mode]) -> str:
    names = {m.name for m in modes}
    if name not in names:
        return name
    n = 2
    while f"{name} ({n})" in names:
        n += 1
    return f"{name} ({n})"


def hotkey_conflicts(modes: list[Mode], fixed: dict[str, str] | None = None) -> list[str]:
    """同一個熱鍵被兩個以上的模式（或固定熱鍵）用到時，列出來給設定頁提醒。"""
    from .hotkeys import parse_combo
    owners: dict = {}
    for label, combo in (fixed or {}).items():
        try:
            owners.setdefault(parse_combo(combo), []).append(label)
        except ValueError:
            pass
    for m in modes:
        if not m.enabled or not m.hotkey:
            continue
        try:
            owners.setdefault(parse_combo(m.hotkey), []).append(f"模式「{m.name}」")
        except ValueError:
            pass
    return [f"{'、'.join(v)} 用了同一個熱鍵" for v in owners.values() if len(v) > 1]


# ---------------------------------------------------------------- 排程
def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def in_schedule(mode: Mode, now: datetime | None = None) -> bool:
    """現在在不在排定的時間裡。結束比開始早代表跨午夜（例如 22:00～01:00）。"""
    if mode.trigger != "schedule" or not mode.enabled:
        return False
    now = now or datetime.now()
    a, b = _minutes(mode.start_time), _minutes(mode.end_time)
    t = now.hour * 60 + now.minute
    if a == b:
        return False
    if a < b:
        day = now.weekday()
        return a <= t < b and (not mode.days or day in mode.days)
    # 跨午夜：午夜後那一段算前一天開始的
    if t >= a:
        day = now.weekday()
        return not mode.days or day in mode.days
    if t < b:
        day = (now.weekday() - 1) % 7
        return not mode.days or day in mode.days
    return False


def describe_trigger(mode: Mode) -> str:
    hk = mode.hotkey.upper() if mode.hotkey else ""
    if mode.trigger == "hold":
        return f"按住 {hk}" if hk else "按住熱鍵（還沒設）"
    if mode.trigger == "toggle":
        return f"按 {hk} 開／關" if hk else "從控制條「模式」開關"
    days = "每天" if not mode.days or len(mode.days) == 7 else "星期" + "、".join(WEEKDAYS[d] for d in mode.days)
    extra = f"，{hk} 手動開關" if hk else ""
    return f"{days} {mode.start_time}～{mode.end_time} 自動{extra}"


def describe(mode: Mode) -> str:
    """模式清單上每一列的第二行。"""
    act = dict(ACTIONS).get(mode.action, "").split("（")[0]
    if mode.action == "translate":
        act = f"翻成{mode.target_lang}"
    src = ("電腦聲音" if mode.source == "speaker" else "麥克風") + (f"：{mode.device}" if mode.device else "（預設）")
    out = "字幕範圍" if mode.output == "subtitle" else "小窗"
    if mode.action == "cue":
        out = "投影片灰框"
    log = "，存紀錄" if mode.save_log else ""
    return f"{act}｜{src}｜{describe_trigger(mode)}｜{out}{log}"


# ---------------------------------------------------------------- 切段（持續聽的時候）
class Segmenter:
    """一直聽的時候，把聲音切成一句一句：講完停頓 quiet 秒就切；一直講不停，到 max 秒也切。

    每 0.1 秒左右餵一次音量（feed），回傳 None 或 (開始秒, 結束秒)。秒數從開始錄算起。
    """

    def __init__(self, quiet_seconds: float = 0.8, max_seconds: float = 8.0, threshold: float = 0.01,
                 block_seconds: float = 0.1, min_speech: float = 0.4, pre_roll: float = 0.3):
        self.quiet_needed = quiet_seconds
        self.max_seconds = max_seconds
        self.threshold = threshold
        self.block = block_seconds
        self.min_speech = min_speech
        self.pre_roll = pre_roll
        self.t = 0.0
        self.seg_start: float | None = None
        self.heard = 0.0
        self.quiet = 0.0

    def feed(self, level: float):
        start_t = self.t
        self.t += self.block
        loud = level >= self.threshold
        if self.seg_start is None:
            if loud:
                self.seg_start = max(0.0, start_t - self.pre_roll)
                self.heard, self.quiet = self.block, 0.0
            return None
        if loud:
            self.heard += self.block
            self.quiet = 0.0
        else:
            self.quiet += self.block
        length = self.t - self.seg_start
        if self.quiet >= self.quiet_needed - 1e-6:
            seg = (self.seg_start, self.t)
            ok = self.heard >= self.min_speech - 1e-6
            self.seg_start = None
            return seg if ok else None
        if length >= self.max_seconds - 1e-6:
            seg = (self.seg_start, self.t)
            # 硬切之後馬上接著下一段（還在講話）
            self.seg_start = self.t
            self.heard, self.quiet = 0.0, 0.0
            return seg
        return None

    def flush(self):
        """停止時把還沒講完的那段交出來。"""
        if self.seg_start is None or self.heard < self.min_speech - 1e-6:
            self.seg_start = None
            return None
        seg = (self.seg_start, self.t)
        self.seg_start = None
        return seg


# ---------------------------------------------------------------- 提示詞
NOT_SLIDE = "這次不是替投影片補充，也不要輸出 JSON 標頭或框的位置，直接照下面的格式回答。\n"


def translate_prompt(text: str, target: str, context: str = "") -> str:
    lines = [
        NOT_SLIDE,
        f"下面是一段語音辨識文字（可能有錯字、同音字，語言不一定）。請翻成「{target}」。",
        "規則：",
        "- 只輸出翻譯，不要解釋、不要加引號、不要寫原文",
        "- 口語、通順，像現場口譯；專有名詞、人名、產品名可以保留原文",
        "- 辨識錯的字依上下文猜正確意思；整段都聽不懂就只回「（聽不清楚）」",
        f"- 原文本來就是{target}的話，整理成通順的句子即可",
    ]
    if context.strip():
        lines.append(f"\n前面幾句（只供參考，不用翻）：\n{context.strip()[-400:]}")
    lines.append(f"\n要翻的這段：\n{text.strip()}")
    return "\n".join(lines)


def seminar_prompt(text: str, context: str = "", deck_hint: str = "") -> str:
    lines = [
        NOT_SLIDE,
        "使用者正在研討會台上報告。下面是台下（或主持人）剛剛說的話，是語音辨識文字，可能有錯字或同音字。",
        "請判斷是不是在發問，並照格式回答：",
        "問題：用一句話寫出對方問了什麼（不是在發問就寫「（不是問題）」）",
        "摘要：一句話整理對方說的重點",
        "可以回答的重點：2～4 點，每點一行，用「- 」開頭，講者能直接講出口",
        "規則：不確定的數字或事實不要編，改寫「（需要會後確認）」。不是問題的話，「可以回答的重點」可以省略。",
    ]
    if deck_hint.strip():
        lines.append(f"\n講者的簡報內容（可以引用）：\n{deck_hint.strip()[:1500]}")
    if context.strip():
        lines.append(f"\n前面的問答（只供參考）：\n{context.strip()[-600:]}")
    lines.append(f"\n剛剛的話：\n{text.strip()}")
    return "\n".join(lines)


def custom_prompt(instruction: str, text: str, context: str = "") -> str:
    lines = [
        NOT_SLIDE,
        "下面是剛剛聽到的一段語音辨識文字（可能有錯字或同音字）。請照使用者的指令處理，用繁體中文、白話。",
        f"使用者的指令：{(instruction or '整理成一句重點').strip()}",
    ]
    if context.strip():
        lines.append(f"\n前面的內容（只供參考）：\n{context.strip()[-400:]}")
    lines.append(f"\n剛剛的內容：\n{text.strip()}")
    return "\n".join(lines)


def build_prompt(mode: Mode, text: str, context: str = "", deck_hint: str = "") -> str | None:
    """None = 這個模式不用問大腦（只記逐字稿）。"""
    if mode.action == "translate":
        return translate_prompt(text, mode.target_lang, context)
    if mode.action == "seminar":
        return seminar_prompt(text, context, deck_hint)
    if mode.action == "custom":
        return custom_prompt(mode.instruction, text, context)
    return None


_FIELD_RX = re.compile(r"^\s*[*#]*\s*(問題|摘要|可以回答的重點|重點)\s*[：:]\s*(.*)$")


_BULLET = re.compile(r"^\s*(?:[-•*]+|\d{1,2}(?:[、)）]|\.(?!\d)))\s*")


def parse_seminar(reply: str) -> dict:
    """把研討會的回答拆成 {question, summary, points, is_question}。"""
    out = {"question": "", "summary": "", "points": [], "is_question": False}
    cur = ""
    for raw in (reply or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        m = _FIELD_RX.match(line)
        if m:
            key, rest = m.group(1), m.group(2).strip()
            cur = {"問題": "question", "摘要": "summary"}.get(key, "points")
            if cur == "points":
                if rest:
                    out["points"].append(_BULLET.sub("", rest).strip())
            else:
                out[cur] = rest
            continue
        if cur == "points" or line[:1] in "-•*":
            p = _BULLET.sub("", line).strip()
            if p:
                out["points"].append(p)
        elif cur in ("question", "summary") and not out[cur]:
            out[cur] = line
    q = out["question"]
    out["is_question"] = bool(q) and "不是問題" not in q and q not in ("無", "（無）")
    out["points"] = out["points"][:6]
    return out


def clean_translation(reply: str) -> str:
    t = re.sub(r"^\s*(翻譯|譯文|Translation)\s*[：:]\s*", "", (reply or "").strip(), flags=re.IGNORECASE)
    return t.strip().strip("「」\"").strip()


# ---------------------------------------------------------------- 紀錄檔
_BAD = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def safe_name(name: str) -> str:
    n = _BAD.sub("_", name).strip(" .") or "模式"
    return n[:40]


class ModeLog:
    """每個模式每天一個 Markdown 檔：logs/<模式名稱>/2026-12-18.md。只存文字，不存聲音。"""

    def __init__(self, root: Path, mode_name: str):
        self.root = Path(root)
        self.mode_name = mode_name

    def path_for(self, when: datetime | None = None) -> Path:
        when = when or datetime.now()
        return self.root / safe_name(self.mode_name) / f"{when:%Y-%m-%d}.md"

    def write(self, heard: str, result: str = "", when: datetime | None = None, title: str = "") -> Path:
        when = when or datetime.now()
        p = self.path_for(when)
        p.parent.mkdir(parents=True, exist_ok=True)
        new = not p.exists()
        with p.open("a", encoding="utf-8") as f:
            if new:
                f.write(f"# {self.mode_name}　{when:%Y-%m-%d}\n\n")
            f.write(f"## {when:%H:%M:%S}{('　' + title) if title else ''}\n\n")
            f.write(f"聽到：{heard.strip()}\n\n")
            if result.strip():
                f.write(result.strip() + "\n\n")
        return p


def stamp() -> str:
    return time.strftime("%H:%M:%S")
