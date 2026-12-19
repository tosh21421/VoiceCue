"""語音轉文字。

- local：本機 faster-whisper（有 NVIDIA 顯卡用 GPU；沒有就自動改用 CPU）
- groq：雲端 Groq 的 whisper-large-v3-turbo（要自己的 Groq 金鑰）
"""
from __future__ import annotations

import io
import json
import os
import sys
import uuid
import wave
from pathlib import Path

import threading

import numpy as np

from .config import APP_DIR

MODELS_DIR = APP_DIR / "models"

# 模型名稱 → Hugging Face 上的來源與 model.bin 大小（setup_env.py 下載時用來檢查完整性）
MODEL_REPOS = {
    "large-v3-turbo": ("dropbox-dash/faster-whisper-large-v3-turbo", 1617884929),
    "small": ("Systran/faster-whisper-small", 483546902),
}


def model_dir(name: str) -> Path:
    return MODELS_DIR / name


def model_ready(name: str) -> bool:
    d = model_dir(name)
    repo = MODEL_REPOS.get(name)
    if not repo:
        return False
    mb = d / "model.bin"
    return mb.exists() and mb.stat().st_size == repo[1] and (d / "config.json").exists()


def _preload_nvidia_dlls() -> list[str]:
    """Windows：把 pip 裝的 cuBLAS / cuDNN 加進 DLL 搜尋路徑並先載入，讓 CTranslate2 找得到。"""
    loaded: list[str] = []
    if sys.platform != "win32":
        return loaded
    import ctypes
    import site
    roots = [Path(p) / "nvidia" for p in site.getsitepackages() + [site.getusersitepackages()]]
    for root in roots:
        if not root.exists():
            continue
        for sub in ("cublas", "cuda_nvrtc", "cudnn"):
            b = root / sub / "bin"
            if b.exists():
                try:
                    os.add_dll_directory(str(b))
                except OSError:
                    pass
                os.environ["PATH"] = str(b) + os.pathsep + os.environ.get("PATH", "")
        for name in ("cublas/bin/cublasLt64_12.dll", "cublas/bin/cublas64_12.dll",
                     "cudnn/bin/cudnn64_9.dll"):
            p = root / name
            if p.exists():
                try:
                    ctypes.WinDLL(str(p))
                    loaded.append(p.name)
                except OSError:
                    pass
    return loaded


def to_wav_bytes(audio: np.ndarray, rate: int = 16000) -> bytes:
    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


PROMPT_TERM_CHARS = 200     # 術語最多放幾個字（Whisper 的提示只看前面一小段，太長反而容易亂寫）


def initial_prompt(hotwords: str, extra: str = "", language: str | None = "zh") -> str:
    """hotwords：你在設定裡填的專有名詞（排前面）；extra：自動從簡報抓的詞。"""
    seen, words, used = set(), [], 0
    for w in ((hotwords or "") + "," + (extra or "")).replace("，", ",").replace("、", ",").split(","):
        w = w.strip()
        if not w or w.lower() in seen:
            continue
        if used + len(w) + 2 > PROMPT_TERM_CHARS:
            break
        seen.add(w.lower())
        words.append(w)
        used += len(w) + 2
    if language not in (None, "", "zh", "auto"):
        return f"Terms: {', '.join(words)}." if words else ""
    if language in (None, "", "auto"):
        base = "Speech may be Chinese, English or other languages. 中文請用繁體字。"
    else:
        base = "以下是繁體中文的簡報口述，請用繁體中文輸出，可能夾雜英文術語。"
    return base + (f"術語：{', '.join(words)}。" if words else "")


class LocalWhisper:
    def __init__(self, model_name: str = "large-v3-turbo", device: str = "auto", hotwords: str = ""):
        self.model_name = model_name
        self.device_pref = device
        self.hotwords = hotwords
        self.deck_terms = ""        # 自動從簡報抓的詞（app 載入簡報後設定）
        self.model = None
        self.device = None
        self.note = ""
        self._lock = threading.Lock()   # 按 F8 和會議模式可能同時要辨識

    def load(self) -> str:
        """載入模型並用 1 秒靜音試跑一次；回傳實際用的裝置說明。"""
        if self.model is not None:
            return self.note
        if not model_ready(self.model_name):
            raise RuntimeError(f"找不到語音模型 {self.model_name}，請先執行 start.bat 的安裝步驟。")
        _preload_nvidia_dlls()
        from faster_whisper import WhisperModel

        path = str(model_dir(self.model_name))
        tries = []
        if self.device_pref in ("auto", "cuda"):
            tries.append(("cuda", "float16"))
        if self.device_pref in ("auto", "cpu"):
            tries.append(("cpu", "int8"))
        last_err = None
        for dev, ctype in tries:
            try:
                m = WhisperModel(path, device=dev, compute_type=ctype,
                                 cpu_threads=max(4, (os.cpu_count() or 8) // 2))
                list(m.transcribe(np.zeros(16000, np.float32), language="zh", beam_size=1)[0])
                self.model, self.device = m, dev
                self.note = "GPU" if dev == "cuda" else "CPU"
                if dev == "cpu" and self.device_pref == "auto":
                    self.note = "CPU（GPU 沒成功啟動，改用 CPU）"
                return self.note
            except Exception as e:  # GPU 函式庫沒裝好時會在這裡失敗
                last_err = e
        raise RuntimeError(f"語音模型載入失敗：{last_err}")

    def transcribe(self, audio: np.ndarray, language: str | None = "zh") -> str:
        """language：zh（預設）、en、ja…；"auto" 或 None = 自動偵測（翻譯模式用）。"""
        with self._lock:
            return self._transcribe(audio, language)

    def _transcribe(self, audio: np.ndarray, language: str | None = "zh") -> str:
        self.load()
        lang = None if language in (None, "", "auto") else language
        segments, info = self.model.transcribe(
            audio, language=lang, beam_size=5 if self.device == "cuda" else 1,
            initial_prompt=initial_prompt(self.hotwords, self.deck_terms, lang), vad_filter=False,
            condition_on_previous_text=False)
        self.last_language = getattr(info, "language", lang) or ""
        return "".join(s.text for s in segments).strip()


class GroqWhisper:
    URL = "https://api.groq.com/openai/v1/audio/transcriptions"

    def __init__(self, api_key: str, hotwords: str = "", timeout: float = 15.0, url: str | None = None):
        self.api_key = api_key
        self.hotwords = hotwords
        self.deck_terms = ""
        self.timeout = timeout
        self.url = url or self.URL
        self.note = "Groq 雲端"

    def load(self) -> str:
        if not self.api_key:
            raise RuntimeError("還沒輸入 Groq 金鑰（設定 → 語音轉文字）。")
        return self.note

    def transcribe(self, audio: np.ndarray, language: str | None = "zh") -> str:
        import urllib.error
        import urllib.request
        self.load()
        boundary = uuid.uuid4().hex
        lang = None if language in (None, "", "auto") else language
        fields = {"model": "whisper-large-v3-turbo",
                  "prompt": initial_prompt(self.hotwords, self.deck_terms, lang), "response_format": "json"}
        if lang:
            fields["language"] = lang
        body = io.BytesIO()
        for k, v in fields.items():
            body.write(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8"))
        body.write(f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"speech.wav\"\r\n"
                   "Content-Type: audio/wav\r\n\r\n".encode("utf-8"))
        body.write(to_wav_bytes(audio))
        body.write(f"\r\n--{boundary}--\r\n".encode("utf-8"))
        req = urllib.request.Request(self.url, data=body.getvalue(), headers={
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": f"multipart/form-data; boundary={boundary}"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return (json.loads(r.read().decode("utf-8")).get("text") or "").strip()
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"Groq 語音辨識錯誤（{e.code}）") from e
        except urllib.error.URLError as e:
            raise RuntimeError(f"連不上 Groq：{e.reason}") from e
