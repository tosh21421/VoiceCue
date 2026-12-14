"""顯示「現在是誰在回答」：雲端的哪個 Claude，或本機的哪個伺服器（Ollama / llama.cpp / LM Studio…）跑哪個模型。

兩段資訊：
  1. 設定上寫的（馬上就有）：label_from_settings()
  2. 實際回答的（回答時才知道）：各個大腦會送出 on_event("model", 名稱)，
     例如 Claude Code 自己的預設模型、或 Claude 備援換成別的模型時，會顯示真正用到的那個。
本機伺服器是哪一種，用 probe_local() 去問一下伺服器（只連你填的網址，不連外）。
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}

# 常見本機伺服器的預設埠（只是猜；probe_local 問到的才算數）
PORT_GUESS = {11434: "Ollama", 1234: "LM Studio", 8080: "llama.cpp", 8000: "vLLM",
              5000: "text-generation-webui", 5001: "KoboldCpp", 1337: "Jan", 4891: "GPT4All"}


def _host_port(url: str) -> tuple[str, int | None]:
    try:
        u = urllib.parse.urlparse(url if "://" in url else "http://" + url)
        return (u.hostname or ""), u.port
    except ValueError:
        return "", None


def where_text(url: str) -> str:
    host, _ = _host_port(url)
    if not host or host in LOCAL_HOSTS:
        return "本機"
    if host.startswith(("192.168.", "10.", "172.")) or host.endswith(".local"):
        return f"區網 {host}"
    return f"遠端 {host}"


def guess_server(url: str) -> str:
    _, port = _host_port(url)
    return PORT_GUESS.get(port or 0, "")


def short_claude(model: str) -> str:
    """claude-opus-5-5 → Opus 5.5（看不懂的就原樣顯示）。"""
    m = (model or "").strip()
    if not m.startswith("claude-"):
        return m
    parts = m[len("claude-"):].split("-")
    family = parts[0].capitalize() if parts else ""
    nums = [p for p in parts[1:] if p.isdigit() and len(p) <= 2]
    return f"{family} {'.'.join(nums)}".strip() if family and nums else m


def label_from_settings(s, local_server: str = "", actual: str = "") -> str:
    """控制條上那一行。actual = 實際回答過的模型（有的話優先顯示）。"""
    brain = getattr(s, "brain", "")
    if brain == "cli":
        model = actual or getattr(s, "cli_model", "")
        name = short_claude(model) if model else "Claude Code 預設（回答一次後顯示）"
        return f"雲端・Claude Code（claude -p）・{name}"
    if brain == "claude":
        model = actual or getattr(s, "claude_model", "")
        return f"雲端・Claude API 金鑰・{short_claude(model) or '未設定模型'}"
    if brain == "openai":
        url = getattr(s, "openai_url", "")
        host = urllib.parse.urlsplit(url).hostname or ""
        vendor = "OpenAI" if host.endswith("openai.com") else (host or "OpenAI 相容服務")
        model = actual or getattr(s, "openai_model", "") or "未設定模型"
        return f"雲端・{vendor}・{model}"
    if brain == "local":
        url = getattr(s, "local_url", "")
        server = local_server or guess_server(url) or "OpenAI 相容伺服器"
        model = actual or getattr(s, "local_model", "") or "伺服器目前載入的模型"
        return f"{where_text(url)}・{server}・{model}"
    if brain == "cli_custom":
        cmd = (getattr(s, "cli_custom_command", "") or "").split()
        tool = cmd[0] if cmd else "其他 CLI"
        return f"其他命令列工具・{tool}・{actual or '模型由該工具決定'}"
    if brain == "demo":
        return "示範模式（沒有連任何模型）"
    return f"大腦：{brain}"


def _get_json(url: str, timeout: float):
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        server_header = r.headers.get("Server", "") or ""
        return json.loads(r.read().decode("utf-8", "replace") or "null"), server_header


def probe_local(base_url: str, timeout: float = 1.5) -> dict:
    """問本機伺服器是哪一種、有哪些模型。回傳 {"server": str, "models": [..], "loaded": str}。

    只連 base_url 那台；連不上就回猜測值。不會送出任何提示文字。
    """
    base = (base_url or "").rstrip("/")
    root = base[:-3] if base.endswith("/v1") else base
    out = {"server": "", "models": [], "loaded": "", "reachable": False}
    # Ollama：/api/version、/api/ps（目前載入記憶體的模型）
    try:
        data, _ = _get_json(root + "/api/version", timeout)
        if isinstance(data, dict) and "version" in data:
            out.update(server=f"Ollama {data['version']}", reachable=True)
            try:
                ps, _ = _get_json(root + "/api/ps", timeout)
                names = [m.get("name") or m.get("model") for m in (ps or {}).get("models", [])]
                out["loaded"] = ", ".join(n for n in names if n)
            except Exception:
                pass
    except Exception:
        pass
    # llama.cpp server：/props 有 model_path 或 default_generation_settings
    if not out["server"]:
        try:
            data, _ = _get_json(root + "/props", timeout)
            if isinstance(data, dict) and ("default_generation_settings" in data or "model_path" in data):
                out.update(server="llama.cpp", reachable=True)
                path = data.get("model_path") or ""
                if path:
                    out["loaded"] = path.replace("\\", "/").rsplit("/", 1)[-1]
        except Exception:
            pass
    # LM Studio：/api/v0/models 有 state=loaded
    if not out["server"]:
        try:
            data, _ = _get_json(root + "/api/v0/models", timeout)
            items = (data or {}).get("data") if isinstance(data, dict) else None
            if isinstance(items, list) and items and "state" in items[0]:
                out.update(server="LM Studio", reachable=True)
                out["loaded"] = ", ".join(m.get("id", "") for m in items if m.get("state") == "loaded")
        except Exception:
            pass
    # 通用：/v1/models
    try:
        data, header = _get_json(base + "/models", timeout)
        items = (data or {}).get("data") if isinstance(data, dict) else None
        if isinstance(items, list):
            out["reachable"] = True
            out["models"] = [m.get("id", "") for m in items if isinstance(m, dict) and m.get("id")]
            if not out["server"]:
                owners = {str(m.get("owned_by", "")).lower() for m in items if isinstance(m, dict)}
                if "llamacpp" in owners:
                    out["server"] = "llama.cpp"
                elif "vllm" in owners:
                    out["server"] = "vLLM"
                elif "library" in owners:
                    out["server"] = "Ollama"
                elif "llama" in header.lower():
                    out["server"] = "llama.cpp"
    except Exception:
        pass
    if not out["server"]:
        g = guess_server(base)
        out["server"] = (g + "（猜的）") if g else ""
    return out


def local_detail_text(info: dict, configured_model: str = "") -> str:
    """滑鼠停在模型那一行時的說明。"""
    lines = [f"伺服器：{info.get('server') or '認不出來'}"]
    if not info.get("reachable"):
        lines.append("現在連不上（伺服器沒開，或網址填錯）")
    if configured_model:
        lines.append(f"設定指定的模型：{configured_model}")
    if info.get("loaded"):
        lines.append(f"目前載入記憶體的模型：{info['loaded']}")
    if info.get("models"):
        more = "…" if len(info["models"]) > 8 else ""
        lines.append("可用模型：" + ", ".join(info["models"][:8]) + more)
    return "\n".join(lines)


_NOT_CHAT = ("embedding", "whisper", "tts", "dall-e", "moderation", "transcribe", "image", "audio", "realtime",
             "search", "davinci", "babbage")


def list_openai_models(base_url: str, api_key: str, timeout: float = 8.0) -> list[str]:
    """GET {base}/models，回傳能聊天的模型名稱（排掉語音、畫圖、向量那些）。只送金鑰。"""
    req = urllib.request.Request(base_url.rstrip("/") + "/models",
                                 headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise RuntimeError("金鑰不對或沒有權限") from None
        raise RuntimeError(f"伺服器回 {e.code}") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"連不上（{e.reason}）") from None
    ids = [m.get("id", "") for m in (data.get("data") or []) if isinstance(m, dict)]
    ids = [i for i in ids if i and not any(w in i.lower() for w in _NOT_CHAT)]
    return sorted(set(ids), reverse=True)
