"""錄「電腦正在播的聲音」（Teams、Meet、影片裡別人講的話），不錄你的麥克風。

Windows 用 WASAPI loopback，靠 soundcard 套件（純 Python，約 44 KB，安裝時另外問）。
錄的時候在背景執行緒一直收聲音，存成 16 kHz 單聲道：
- read_since(cursor)：拿某個位置之後的新聲音（名詞小抄每隔十幾秒拿一次）
- stop()：停止並拿全部（按一下開始、再按一下或對方講完自動停）
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable

import numpy as np

from .audio import TARGET_RATE, resample_to_16k

log = logging.getLogger("voicecue")

NATIVE_RATE = 48000
BLOCK_SECONDS = 0.1


_load_error = ""


def _is_cofail(e: BaseException) -> bool:
    """soundcard 0.4.x 的已知問題：載入它的那個執行緒如果已經初始化過 COM（多執行緒模式），
    Windows 回 S_FALSE，它卻當成錯誤丟出 "Error 0x100000001"。"""
    return isinstance(e, RuntimeError) and "0x100000001" in str(e)


def import_soundcard():
    """載入 soundcard。遇到上面那個 COM 問題，就換一條乾淨的執行緒再載一次。"""
    global _load_error
    try:
        import soundcard as sc
        _load_error = ""
        return sc
    except Exception as e:  # noqa: BLE001
        if not _is_cofail(e):
            _load_error = f"{e.__class__.__name__}: {e}"
            log.warning("載入 soundcard 失敗：%s", _load_error, exc_info=True)
            raise
    box: dict = {}

    def load():
        try:
            import soundcard as sc2
            box["sc"] = sc2
        except Exception as e2:  # noqa: BLE001
            box["err"] = e2
    t = threading.Thread(target=load, name="soundcard-import", daemon=True)
    t.start()
    t.join(10)
    if "sc" in box:
        _load_error = ""
        log.info("soundcard 換執行緒載入成功（避開 COM 已初始化的問題）")
        return box["sc"]
    err = box.get("err") or RuntimeError("載入 soundcard 逾時")
    _load_error = f"{err.__class__.__name__}: {err}"
    log.warning("載入 soundcard 失敗（換執行緒也不行）：%s", _load_error)
    raise err


def installed() -> bool:
    """套件檔案在不在（不代表載得起來）。"""
    import importlib.util
    try:
        return importlib.util.find_spec("soundcard") is not None
    except Exception:  # noqa: BLE001
        return False


def available() -> bool:
    try:
        import_soundcard()
        return True
    except Exception:  # noqa: BLE001
        return False


def load_error() -> str:
    """最近一次載入失敗的原因（空字串 = 沒失敗）。"""
    return _load_error


def status_text() -> str:
    """設定頁顯示用：已安裝／沒安裝／裝了但載不起來（附原因）。"""
    if available():
        return "已安裝。"
    if not installed():
        return "沒安裝。執行 setup-again.bat，它會先問你要不要裝（soundcard，約 0.04 MB）。"
    return ("檔案在，但載不起來：" + (load_error() or "原因不明")[:160] +
            "。voicecue.log 裡有完整的錯誤訊息。")


def list_output_devices() -> list[str]:
    try:
        sc = import_soundcard()
        return [s.name for s in sc.all_speakers()]
    except Exception:  # noqa: BLE001
        return []


def rms(audio: np.ndarray) -> float:
    a = np.asarray(audio, dtype=np.float32)
    return float(np.sqrt(np.mean(a * a))) if a.size else 0.0


def is_silent(audio: np.ndarray, threshold: float = 0.004) -> bool:
    """整段幾乎沒聲音（只有底噪）。"""
    return rms(audio) < threshold


class _SoundcardSource:
    """真正去 Windows 拿喇叭聲音的部分。測試時換成假的。"""

    def __init__(self, device_name: str = "", rate: int = NATIVE_RATE):
        self.device_name = device_name
        self.rate = rate
        self._ctx = None
        self._rec = None

    def __enter__(self):
        # 先載入 soundcard，再替這條執行緒初始化 COM。順序反過來的話，
        # soundcard 第一次載入時會撞到它自己的 "Error 0x100000001" 問題。
        sc = import_soundcard()
        try:  # 每個執行緒都要先初始化 COM，不然 Windows 的音訊介面會拒絕
            import ctypes
            ctypes.windll.ole32.CoInitializeEx(None, 0)
        except Exception:
            pass
        spk = None
        if self.device_name:
            spk = next((s for s in sc.all_speakers() if s.name == self.device_name), None)
        if spk is None:
            spk = sc.default_speaker()
        self.name = spk.name
        mic = sc.get_microphone(id=str(spk.name), include_loopback=True)
        self._ctx = mic.recorder(samplerate=self.rate)
        self._rec = self._ctx.__enter__()
        return self

    def read(self, frames: int) -> np.ndarray:
        data = self._rec.record(numframes=frames)
        data = np.asarray(data, dtype=np.float32)
        return data.mean(axis=1) if data.ndim == 2 else data.reshape(-1)

    def __exit__(self, *exc):
        if self._ctx is not None:
            try:
                self._ctx.__exit__(*exc)
            except Exception:
                pass
        return False


class LoopbackCapture:
    """在背景錄喇叭的聲音。keep_seconds=0 代表全部留著（最多 max_seconds）。"""

    def __init__(self, device_name: str = "", keep_seconds: float = 0, max_seconds: float = 600,
                 source_factory: Callable[[], object] | None = None, rate: int = NATIVE_RATE,
                 on_level: Callable[[float], None] | None = None):
        self.rate = rate
        self.keep = int((keep_seconds or max_seconds) * rate)
        self.source_factory = source_factory or (lambda: _SoundcardSource(device_name, rate))
        self.on_level = on_level
        self._buf = np.zeros(0, np.float32)
        self._start = 0          # _buf[0] 是開始錄之後第幾個樣本（原始取樣率）
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.error: str = ""
        self.device = ""
        self.started_at = 0.0
        self._ready = threading.Event()

    # ---- 控制
    def start(self, wait: float = 3.0) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        self._ready.clear()
        self.started_at = time.monotonic()
        self._thread = threading.Thread(target=self._run, name="loopback", daemon=True)
        self._thread.start()
        self._ready.wait(wait)
        if self.error:
            raise RuntimeError(self.error)

    def _run(self) -> None:
        frames = int(self.rate * BLOCK_SECONDS)
        try:
            with self.source_factory() as src:
                self.device = getattr(src, "name", "") or ""
                self._ready.set()
                while not self._stop.is_set():
                    chunk = src.read(frames)
                    if chunk.size:
                        self._append(chunk)
                        if self.on_level:
                            self.on_level(rms(chunk))
        except Exception as e:
            log.exception("錄電腦聲音失敗")
            self.error = _friendly(e)
        finally:
            self._ready.set()

    def _append(self, chunk: np.ndarray) -> None:
        with self._lock:
            self._buf = np.concatenate([self._buf, chunk.astype(np.float32)])
            extra = self._buf.size - self.keep
            if extra > 0:
                self._buf = self._buf[extra:]
                self._start += extra

    def stop(self) -> np.ndarray:
        self._stop.set()
        t, self._thread = self._thread, None
        if t is not None:
            t.join(timeout=2)
        with self._lock:
            data = self._buf
        return resample_to_16k(data, self.rate)

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    # ---- 讀
    @property
    def total(self) -> int:
        """開始到現在一共收了幾個樣本（原始取樣率）。"""
        with self._lock:
            return self._start + self._buf.size

    def seconds(self) -> float:
        return self.total / self.rate

    def read_since(self, cursor: int, overlap_seconds: float = 0.0) -> tuple[np.ndarray, int]:
        """拿 cursor 之後的新聲音（往前多拿 overlap 秒，避免一句話被切在中間）。回傳（16 kHz 聲音, 新 cursor）。"""
        with self._lock:
            end = self._start + self._buf.size
            begin = max(self._start, cursor - int(overlap_seconds * self.rate))
            data = self._buf[begin - self._start:]
        return resample_to_16k(data, self.rate), end

    def read_range(self, begin: int, end: int) -> np.ndarray:
        """拿第 begin～end 個樣本（原始取樣率；已經被丟掉的部分就從還留著的開始）。回傳 16 kHz。"""
        with self._lock:
            b = max(self._start, int(begin))
            e = min(self._start + self._buf.size, int(end))
            data = self._buf[b - self._start:e - self._start] if e > b else np.zeros(0, np.float32)
        return resample_to_16k(data, self.rate)

    def tail(self, seconds: float) -> np.ndarray:
        with self._lock:
            data = self._buf[-int(seconds * self.rate):] if seconds > 0 else self._buf
        return resample_to_16k(data, self.rate)


def _friendly(e: Exception) -> str:
    msg = str(e) or e.__class__.__name__
    if isinstance(e, ImportError) and (getattr(e, "name", "") == "soundcard" or "named 'soundcard'" in msg):
        return "還沒裝錄電腦聲音的套件：雙擊 setup-again.bat，選裝「會議小抄」那一項。"
    if isinstance(e, ImportError) or _is_cofail(e):
        return (f"錄電腦聲音的套件載不起來：{e.__class__.__name__}: {msg[:120]}"
                "（voicecue.log 裡有完整訊息，可以傳給我看）")
    return f"錄不到電腦的聲音：{msg}"


class SpeechEndDetector:
    """判斷「對方講完了」：先聽到說話，之後連續 quiet_seconds 秒都很安靜就算講完。
    一直沒人講話的話，等 wait_seconds 秒後放棄。"""

    def __init__(self, quiet_seconds: float = 3.0, wait_seconds: float = 30.0,
                 threshold: float = 0.01, block_seconds: float = BLOCK_SECONDS):
        self.quiet_needed = quiet_seconds
        self.wait_seconds = wait_seconds
        self.threshold = threshold
        self.block = block_seconds
        self.heard = 0.0       # 累積聽到幾秒的說話
        self.quiet = 0.0       # 目前連續安靜幾秒
        self.elapsed = 0.0

    def feed(self, level: float) -> str:
        """每收到一小段（約 0.1 秒）呼叫一次。回傳 "" / "done"（講完了）/ "nobody"（一直沒人講）。"""
        self.elapsed += self.block
        if level >= self.threshold:
            self.heard += self.block
            self.quiet = 0.0
        else:
            self.quiet += self.block
        if self.heard >= 0.5 - 1e-6 and self.quiet >= self.quiet_needed - 1e-6:
            return "done"
        if self.heard < 0.5 - 1e-6 and self.elapsed >= self.wait_seconds - 1e-6:
            return "nobody"
        return ""
