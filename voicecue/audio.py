"""按住熱鍵時錄音：用 sounddevice 開麥克風，放開後交出 16kHz 單聲道的聲音陣列。"""
from __future__ import annotations

import threading

import numpy as np

TARGET_RATE = 16000


def resample_to_16k(audio: np.ndarray, rate: int) -> np.ndarray:
    audio = np.asarray(audio, dtype=np.float32).reshape(-1)
    if rate == TARGET_RATE or audio.size == 0:
        return audio
    n_out = int(round(audio.size * TARGET_RATE / rate))
    if n_out <= 1:
        return np.zeros(0, dtype=np.float32)
    x_old = np.linspace(0.0, 1.0, num=audio.size, endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=n_out, endpoint=False)
    return np.interp(x_new, x_old, audio).astype(np.float32)


def list_input_devices() -> list[str]:
    try:
        import sounddevice as sd
        return [d["name"] for d in sd.query_devices() if d.get("max_input_channels", 0) > 0]
    except Exception:
        return []


class Recorder:
    def __init__(self, device_name: str = ""):
        self.device_name = device_name
        self._chunks: list[np.ndarray] = []
        self._stream = None
        self._rate = TARGET_RATE
        self._lock = threading.Lock()

    def _device_index(self):
        if not self.device_name:
            return None
        import sounddevice as sd
        for i, d in enumerate(sd.query_devices()):
            if d["name"] == self.device_name and d.get("max_input_channels", 0) > 0:
                return i
        return None

    def start(self) -> None:
        import sounddevice as sd
        if self._stream is not None:
            return
        self._chunks = []
        dev = self._device_index()
        try:
            self._rate = TARGET_RATE
            sd.check_input_settings(device=dev, samplerate=TARGET_RATE, channels=1)
        except Exception:
            info = sd.query_devices(dev, "input")
            self._rate = int(info["default_samplerate"])

        def cb(indata, frames, time_info, status):  # noqa: ARG001
            with self._lock:
                self._chunks.append(indata[:, 0].copy())

        self._stream = sd.InputStream(device=dev, channels=1, samplerate=self._rate,
                                      dtype="float32", callback=cb)
        self._stream.start()

    def stop(self) -> np.ndarray:
        s, self._stream = self._stream, None
        if s is not None:
            try:
                s.stop()
                s.close()
            except Exception:
                pass
        with self._lock:
            data = np.concatenate(self._chunks) if self._chunks else np.zeros(0, np.float32)
            self._chunks = []
        return resample_to_16k(data, self._rate)

    @property
    def recording(self) -> bool:
        return self._stream is not None


class MicSource:
    """一直聽某支麥克風／USB 音效卡（給「模式」持續聽用）。介面跟 loopback 的音源一樣：
    with 開啟、read(frames) 拿一段單聲道聲音、name 是裝置名稱。"""

    def __init__(self, device_name: str = "", rate: int | None = None):
        self.device_name = device_name
        self.rate = rate or pick_rate(device_name)
        self.name = device_name or "預設麥克風"
        self._stream = None

    def _device_index(self):
        if not self.device_name:
            return None
        import sounddevice as sd
        for i, d in enumerate(sd.query_devices()):
            if d["name"] == self.device_name and d.get("max_input_channels", 0) > 0:
                return i
        raise RuntimeError(f"找不到麥克風「{self.device_name}」，可能沒插上。請到 ⚙ → 模式 重新選。")

    def __enter__(self):
        import sounddevice as sd
        dev = self._device_index()
        try:
            info = sd.query_devices(dev, "input")
            self.name = info.get("name") or self.name
        except Exception:
            pass
        self._stream = sd.InputStream(device=dev, channels=1, samplerate=self.rate, dtype="float32")
        self._stream.start()
        return self

    def read(self, frames: int) -> np.ndarray:
        data, _overflow = self._stream.read(frames)
        return np.asarray(data, dtype=np.float32)[:, 0].copy()

    def __exit__(self, *exc):
        s, self._stream = self._stream, None
        if s is not None:
            try:
                s.stop()
                s.close()
            except Exception:
                pass
        return False


def pick_rate(device_name: str = "") -> int:
    """先試 16 kHz（省去轉換），不行就用裝置自己的取樣率。"""
    try:
        import sounddevice as sd
        dev = None
        if device_name:
            for i, d in enumerate(sd.query_devices()):
                if d["name"] == device_name and d.get("max_input_channels", 0) > 0:
                    dev = i
                    break
        try:
            sd.check_input_settings(device=dev, samplerate=TARGET_RATE, channels=1)
            return TARGET_RATE
        except Exception:
            return int(sd.query_devices(dev, "input")["default_samplerate"])
    except Exception:
        return TARGET_RATE
