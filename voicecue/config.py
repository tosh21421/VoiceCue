"""設定檔：存在程式資料夾裡的 settings.json，跟著資料夾走（借來的電腦也一樣）。

透明度的定義：數字越大越透明。0 = 完全不透明的灰框，100 = 完全看不到灰底。
"""
from __future__ import annotations

import json
import os
import threading
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
DEFAULT_PATH = APP_DIR / "settings.json"

TRANSPARENCY_MIN = 0
TRANSPARENCY_MAX = 95  # 留一點灰底，免得框整個消失找不到
TRANSPARENCY_STEP = 10


def clamp_transparency(value) -> int:
    try:
        v = int(round(float(value)))
    except (TypeError, ValueError):
        v = 60
    return max(TRANSPARENCY_MIN, min(TRANSPARENCY_MAX, v))


BAR_TRANSPARENCY_MAX = 80  # 控制條最多 80% 透明，免得找不到


def clamp_bar_transparency(value) -> int:
    try:
        v = int(round(float(value)))
    except (TypeError, ValueError):
        v = 0
    return max(0, min(BAR_TRANSPARENCY_MAX, v))


def transparency_to_alpha(transparency: int) -> int:
    """透明度（越大越透明）轉成 Qt 的 alpha（0~255，越大越不透明）。"""
    t = clamp_transparency(transparency)
    return int(round(255 * (100 - t) / 100))


@dataclass
class Settings:
    # 外觀
    transparency: int = 60
    screen_index: int = 0           # 補充框要出現在第幾個螢幕（0 = 主螢幕）
    control_bar_pos: list = field(default_factory=lambda: [-1, -1])
    font_family: str = "Microsoft JhengHei UI"
    auto_hide_seconds: int = 20     # 補充寫完後幾秒自動淡出（0 = 不自動收）
    min_box_width: float = 0.30     # 補充內容框最小寬度（螢幕寬的比例）
    min_box_height: float = 0.26
    bar_transparency: int = 0       # 控制條本身的透明度（跟補充框分開），越大越透明
    bar_start_hidden: bool = False  # 開程式時先把控制條藏起來
    send_screenshot: bool = False   # 附上螢幕截圖（所有大腦共用）；預設關，關著就不截圖
    shot_frame: str = "talk"        # 截圖提示框：talk（按住說話時）/ always（一直）/ off

    # 熱鍵（pynput 名稱，用 + 連接）
    hotkey_talk: str = "f8"
    hotkey_dismiss: str = "f9"
    hotkey_pin: str = "shift+f9"
    hotkey_more_transparent: str = "ctrl+shift+up"
    hotkey_less_transparent: str = "ctrl+shift+down"
    hotkey_toggle_bar: str = "ctrl+f9"        # 隱藏／叫回控制條
    hotkey_toggle_shot: str = "shift+f8"      # 附上螢幕截圖 開／關

    # 收音與語音轉文字
    mic_device: str = ""            # 空字串 = 系統預設麥克風
    stt_backend: str = "local"      # local（本機 faster-whisper）/ groq（雲端）
    stt_model: str = "large-v3-turbo"  # large-v3-turbo / small
    stt_device: str = "auto"        # auto / cuda / cpu
    hotwords: str = ""              # 例如「FPGA, Python, API」；你存過的設定不受影響
    auto_hotwords: bool = True      # 自動把簡報上的英文術語和短標題當成專有名詞
    reply_style: str = "auto"       # auto（看你說的話）/ bullets（一律條列）/ spoken（一律口語）
    style_note: str = ""            # 自訂說話方式，例如「語氣輕鬆，像跟同事解釋」
    default_skill: str = ""         # 預設技能的名字（skills/ 資料夾）；空字串 = 不用
    skill_dirs: list = field(default_factory=list)  # 其他技能資料夾（1.0.1），直接讀、不搬檔

    # 簡報（.pptx / .pdf / .docx；欄位名稱沿用 v0.1）
    pptx_path: str = ""

    # 指定資料夾（本機搜尋）與上網
    kb_folders: list = field(default_factory=list)
    kb_always: bool = False         # 打開：每次都順便查資料夾（不用口述）
    kb_rescan_minutes: int = 5      # 每幾分鐘看一次資料夾有沒有改過的檔（只重讀改過的）；0 = 不自動看（1.1.0）
    kb_summary_enabled: bool = True # AI 一句話摘要：替每個檔寫一句話（用目前的大腦；可關）（1.1.0）
    kb_summary_confirmed: bool = False  # 第一次送檔案內容前問過、勾了「以後不用問」
    kb_summary_max_files: int = 500 # 每次開程式最多補幾個檔的摘要
    allow_web: bool = True          # 關掉：講者說「上網找」也不會上網
    web_timeout_seconds: int = 90   # 上網搜尋比較久，保險絲另外放寬

    # 大腦
    brain: str = "cli"              # cli（本機 claude -p）/ claude（API 金鑰）/ openai / local / cli_custom / demo
    claude_model: str = "claude-opus-5-5"
    claude_effort: str = "low"
    local_url: str = "http://127.0.0.1:1234/v1"   # OpenAI 相容的本地伺服器
    local_model: str = ""
    local_vision: bool = False      # 本地模型看得懂圖才打開
    openai_url: str = "https://api.openai.com/v1"   # OpenAI（或其他 OpenAI 相容的雲端服務）
    openai_model: str = ""          # 一定要填；設定頁有「讀取模型清單」
    openai_vision: bool = True
    # computer-use 模式（預設不開；要 Claude）
    cu_enabled: bool = False
    cu_screen: int = -1             # -1 = 跟「顯示補充的螢幕」同一個
    cu_max_steps: int = 30
    cu_max_minutes: int = 10
    cu_excel: bool = True           # 有裝 pywin32 時，Excel 用內建介面直接改
    hotkey_cu: str = ""             # 按一下：下一句一定交給 computer-use
    # 會議模式（v0.8）：只錄電腦喇叭播出的聲音，結果只顯示在你自己的小窗
    meet_device: str = ""           # 聽哪個喇叭／耳機；空字串 = Windows 預設
    meet_brain: str = ""            # 會議用哪個大腦；空字串 = 跟主程式一樣
    meet_interval: int = 15         # 名詞小抄每幾秒整理一次
    meet_quiet_seconds: float = 3.0 # 回答問題：對方安靜幾秒算講完
    meet_wait_seconds: int = 30     # 回答問題：按了之後幾秒都沒人講話就放棄
    meet_max_seconds: int = 300     # 回答問題：最多錄幾秒
    meet_hide_from_share: bool = True   # 分享螢幕、錄影、截圖時看不到小窗
    meet_panel_geom: list = field(default_factory=list)
    hotkey_meet_answer: str = "ctrl+f8"         # 按一下開始錄別人的問題，再按一下提早停
    hotkey_meet_glossary: str = "ctrl+shift+f8" # 名詞小抄 開／關
    # 自訂模式（1.2.0）：每個模式＝聽哪裡＋怎麼開關＋怎麼處理＋結果放哪；格式見 modes.py
    modes: list = field(default_factory=list)       # 空的話第一次讀設定時放入三個內建模式
    mode_panel_geom: dict = field(default_factory=dict)   # 模式 id → 小窗位置 [x, y, w, h]
    mode_hide_from_share: bool = True               # 模式小窗在分享螢幕、錄影、截圖時看不到
    timeout_seconds: int = 18       # 保險絲：時間到還沒有字就顯示逾時
    cli_command: str = "claude"     # Claude Code 指令（找不到時可填完整路徑）
    cli_model: str = ""             # 空字串 = 用 Claude Code 自己的預設模型
    cli_with_image: bool = True     # 舊欄位（v0.5 以前）；v0.6 起改看 send_screenshot
    cli_timeout_seconds: int = 30   # CLI 要先開程式，保險絲放寬一點
    cli_custom_command: str = "copilot -p {prompt}"  # 其他 CLI（純文字輸出），未實測

    @classmethod
    def load(cls, path: Path | None = None) -> "Settings":
        path = Path(path or DEFAULT_PATH)
        s = cls()
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {}
            known = {f.name for f in fields(cls)}
            for k, v in data.items():
                if k in known:
                    setattr(s, k, v)
            # 從 v0.1 升上來：原本預設是要 API 金鑰的 Claude；沒存金鑰的話改用本機 claude -p
            if data and "cli_command" not in data and s.brain == "claude" and not get_secret("claude"):
                s.brain = "cli"
        s.transparency = clamp_transparency(s.transparency)
        s.bar_transparency = clamp_bar_transparency(s.bar_transparency)
        if s.shot_frame not in ("talk", "always", "off"):
            s.shot_frame = "talk"
        if not isinstance(s.kb_folders, list):
            s.kb_folders = [str(s.kb_folders)] if s.kb_folders else []
        s.kb_folders = [str(f) for f in s.kb_folders if f]
        if not isinstance(s.skill_dirs, list):
            s.skill_dirs = [str(s.skill_dirs)] if s.skill_dirs else []
        s.skill_dirs = [str(f) for f in s.skill_dirs if f]
        s.meet_interval = min(60, max(8, int(s.meet_interval or 15)))
        s.meet_quiet_seconds = min(10.0, max(1.0, float(s.meet_quiet_seconds or 3)))
        if not isinstance(s.meet_panel_geom, list):
            s.meet_panel_geom = []
        if not isinstance(s.mode_panel_geom, dict):
            s.mode_panel_geom = {}
        s.sync_modes()
        s._path = path
        return s

    def sync_modes(self) -> None:
        """整理 modes，並讓內建「簡報補充」跟 hotkey_talk、mic_device 一致（那兩個欄位才是 F8 真正用的）。"""
        from . import modes as M
        ms = M.normalize(self.modes, self)
        for m in ms:
            if m.builtin == "cue":
                m.hotkey = (self.hotkey_talk or "f8").strip().lower()
                m.device = self.mic_device or ""
        self.modes = [m.to_dict() for m in ms]

    def save(self, path: Path | None = None) -> None:
        path = Path(path or getattr(self, "_path", DEFAULT_PATH))
        data = asdict(self)
        tmp = path.with_suffix(".tmp")
        with _lock:
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, path)


_lock = threading.Lock()


# ---- 金鑰：存在 Windows 憑證管理員（keyring），不寫進設定檔 ----
_SERVICE = "voicecue-presentation-helper"
_session_secrets: dict[str, str] = {}


def get_secret(name: str) -> str:
    env = {"claude": "ANTHROPIC_API_KEY", "groq": "GROQ_API_KEY", "local": "VOICECUE_LOCAL_KEY", "openai": "OPENAI_API_KEY"}.get(name)
    if name in _session_secrets:
        return _session_secrets[name]
    try:
        import keyring  # type: ignore
        v = keyring.get_password(_SERVICE, name)
        if v:
            return v
    except Exception:
        pass
    return os.environ.get(env, "") if env else ""


def set_secret(name: str, value: str) -> bool:
    """回傳 True 表示已存進憑證管理員；False 表示只在這次開著的期間有效。"""
    value = (value or "").strip()
    _session_secrets[name] = value
    try:
        import keyring  # type: ignore
        if value:
            keyring.set_password(_SERVICE, name, value)
        else:
            try:
                keyring.delete_password(_SERVICE, name)
            except Exception:
                pass
        return True
    except Exception:
        return False


def clear_all_secrets() -> None:
    for n in ("claude", "groq", "local", "openai"):
        set_secret(n, "")
