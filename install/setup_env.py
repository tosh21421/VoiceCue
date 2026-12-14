"""安裝小幫手（只用 Python 內建功能）。由 start.bat 呼叫。

原則：
- 先把要裝的套件和模型（名稱、版本、大小、來源）列出來，你按 Y 才裝；按 N 什麼都不裝。
- 全部裝在這個資料夾裡（.venv 和 models），不改系統設定、不寫登錄檔。要移除就整個資料夾刪掉。
- 套件用 pip 的雜湊檢查（--require-hashes）：下載的檔案跟清單上的 SHA-256 不符就拒裝。
- 模型下載時邊算 SHA-256，跟 Hugging Face 回報的值和預期大小比對，不符就刪掉。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = HERE.parent
VENV = APP / ".venv"
MODELS = APP / "models"
SETTINGS = APP / "settings.json"
IS_WINDOWS = os.name == "nt"
MANIFEST = json.loads((HERE / "manifest.json").read_text(encoding="utf-8"))
HF = "https://huggingface.co"
PY_OK = ((3, 12), (3, 14))


def say(msg: str = "") -> None:
    print(msg, flush=True)


def venv_python() -> Path:
    return VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def req_file(tier: str) -> Path:
    return HERE / f"requirements-{tier}.txt"


def marker(tier: str) -> Path:
    return VENV / f"voicecue-{tier}.ok"


def req_hash(tier: str) -> str:
    return hashlib.sha256(req_file(tier).read_bytes()).hexdigest()


def venv_broken() -> bool:
    """.venv 在，但這台電腦跑不動（例如整個資料夾從別台電腦複製過來）。"""
    if not VENV.exists():
        return False
    py = venv_python()
    if not py.exists():
        return True
    try:
        r = subprocess.run([str(py), "-c", "import sys"], capture_output=True, timeout=30)
        return r.returncode != 0
    except (OSError, subprocess.TimeoutExpired):
        return True


# 依序安裝的組；新增一組時要加在這裡，測試會檢查跟 manifest 一致
INSTALL_ORDER = ("core", "whisper", "gpu", "docs", "cu", "meet")

# 只看記號檔不夠（例如 .venv 被換過、套件被刪掉）：這幾組再確認套件的檔案真的在
TIER_CHECK = {"meet": "soundcard/__init__.py"}


def tier_ok(tier: str) -> bool:
    m = marker(tier)
    if not (venv_python().exists() and m.exists() and m.read_text().strip() == req_hash(tier)):
        return False
    rel = TIER_CHECK.get(tier)
    if rel and not any(VENV.glob(f"[Ll]ib*/**/site-packages/{rel}")):
        return False
    return True


def model_ok(name: str) -> bool:
    info = MANIFEST["models"][name]
    d = MODELS / name
    mb = d / "model.bin"
    return mb.exists() and mb.stat().st_size == info["files"]["model.bin"] and \
        all((d / f).exists() for f in info["files"])


def model_size_mb(name: str) -> float:
    return MANIFEST["models"][name]["files"]["model.bin"] / 1e6 + 3


def has_nvidia() -> str:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return ""
    try:
        out = subprocess.run([exe, "--query-gpu=name", "--format=csv,noheader"], capture_output=True,
                             text=True, timeout=10)
        return out.stdout.strip().splitlines()[0] if out.returncode == 0 and out.stdout.strip() else ""
    except Exception:
        return ""


def ask(prompt: str, choices: str = "YN", default: str | None = None) -> str:
    while True:
        try:
            a = input(prompt).strip().upper()[:1]
        except EOFError:
            a = ""
        if not a and default:
            return default
        if a and a in choices:
            return a
        say(f"  請輸入 {' / '.join(choices)}")


def _pkgs(tier: str, skip: set) -> list[dict]:
    return [p for p in MANIFEST["tiers"][tier]["packages"] if (p["name"], p["version"]) not in skip]


def tier_mb(tier: str, skip: set) -> float:
    return sum(p["mb"] for p in _pkgs(tier, skip))


def show_tier(tier: str, skip: set) -> None:
    t = MANIFEST["tiers"][tier]
    rows = _pkgs(tier, skip)
    extra = "（跟上面重複的套件不再列出）" if len(rows) < len(t["packages"]) else ""
    say(f"\n【{t['title']}】共 {len(rows)} 個套件，下載約 {tier_mb(tier, skip):.0f} MB{extra}")
    say(f"  來源：{t['source']}")
    say(f"  {'套件':<28}{'版本':<14}{'大小(MB)':>9}")
    for p in rows:
        say(f"  {p['name']:<30}{p['version']:<16}{p['mb']:>9.1f}")


def show_model(name: str) -> None:
    m = MANIFEST["models"][name]
    say(f"\n【{m['title']}】約 {model_size_mb(name):.0f} MB，授權 {m['license']}")
    say(f"  來源：{HF}/{m['repo']}")
    say(f"  檔案：{', '.join(m['files'])}")
    say(f"  存到：{MODELS / name}")


# ---------------------------------------------------------------- 安裝
def make_venv(base_python: str) -> None:
    if venv_python().exists():
        return
    say(f"\n建立獨立環境：{VENV}")
    subprocess.check_call([base_python, "-m", "venv", str(VENV)])


def pip_install(tier: str) -> None:
    say(f"\n安裝 {MANIFEST['tiers'][tier]['title']} …（會逐一檢查 SHA-256）")
    cmd = [str(venv_python()), "-m", "pip", "install", "--disable-pip-version-check", "--no-input",
           "--require-hashes", "--only-binary=:all:", "--no-deps", "-r", str(req_file(tier))]
    # 中文 Windows 預設用 cp950 讀檔；強制 UTF-8，避免 pip 讀清單時出錯
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    subprocess.check_call(cmd, env=env)
    marker(tier).write_text(req_hash(tier))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def linked_sha256(url: str) -> tuple[str, int]:
    """問 Hugging Face 大檔的 SHA-256（不跟著轉址，讀 X-Linked-Etag）。拿不到回傳空字串。"""
    opener = urllib.request.build_opener(_NoRedirect)
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "voicecue-setup"})
    try:
        resp = opener.open(req, timeout=30)
        headers = resp.headers
    except urllib.error.HTTPError as e:   # 302 會走到這裡，標頭照樣讀得到
        headers = e.headers
    etag = (headers.get("X-Linked-Etag") or "").strip('"').lower()
    size = int(headers.get("X-Linked-Size") or 0)
    return (etag if len(etag) == 64 else ""), size


def download(url: str, dest: Path, expect_size: int | None = None, expect_sha: str = "") -> None:
    part = dest.with_suffix(dest.suffix + ".part")
    h = hashlib.sha256()
    req = urllib.request.Request(url, headers={"User-Agent": "voicecue-setup"})
    with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done, last = 0, -1
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            h.update(chunk)
            done += len(chunk)
            if total > 5_000_000:
                pct = done * 100 // total
                if pct != last:
                    last = pct
                    print(f"\r  {dest.name}：{done / 1e6:,.0f} / {total / 1e6:,.0f} MB（{pct}%）", end="", flush=True)
    if total > 5_000_000:
        print()
    size = part.stat().st_size
    if expect_size and size != expect_size:
        part.unlink(missing_ok=True)
        raise RuntimeError(f"{dest.name} 大小不符（{size} ≠ {expect_size}），已刪除。")
    if expect_sha and h.hexdigest() != expect_sha:
        part.unlink(missing_ok=True)
        raise RuntimeError(f"{dest.name} SHA-256 不符，已刪除。")
    if dest.suffix == ".json":
        json.loads(part.read_text(encoding="utf-8"))   # 壞檔會在這裡被抓到
    os.replace(part, dest)


def download_model(name: str) -> None:
    m = MANIFEST["models"][name]
    d = MODELS / name
    d.mkdir(parents=True, exist_ok=True)
    say(f"\n下載語音模型 {name} 到 {d}")
    for fname, size in m["files"].items():
        dest = d / fname
        url = f"{HF}/{m['repo']}/resolve/main/{fname}"
        if dest.exists() and (size is None or dest.stat().st_size == size):
            continue
        sha = ""
        if size:
            sha, linked = linked_sha256(url)
            if linked and linked != size:
                raise RuntimeError(f"Hugging Face 上的 {fname} 大小跟清單不同（{linked}），停止下載。")
            if not sha:
                say("  （拿不到官方 SHA-256，只比對大小）")
        download(url, dest, size, sha)
        say(f"  ✓ {fname}" + ("（SHA-256 相符）" if sha else ""))


def update_settings(**kv) -> None:
    data = {}
    if SETTINGS.exists():
        try:
            data = json.loads(SETTINGS.read_text(encoding="utf-8"))
        except ValueError:
            data = {}
    data.update(kv)
    SETTINGS.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------------------------------------------------------------- 主流程
def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="只列清單，不安裝")
    ap.add_argument("--ask-again", action="store_true", help="之前選過「先不裝」的項目再問一次")
    args, _unknown = ap.parse_known_args(argv)

    say("=" * 64)
    say(" 簡報語音補充小幫手：安裝檢查")
    say("=" * 64)
    v = sys.version_info[:2]
    if not (PY_OK[0] <= v <= PY_OK[1]):
        say(f"\n目前的 Python 是 {v[0]}.{v[1]}，需要 3.12～3.14。請到 python.org 安裝 3.13 後再執行。")
        return 1

    if venv_broken():
        say(f"\n套件環境 {VENV} 在這台電腦跑不動（多半是整個資料夾從別台電腦複製過來，")
        say("它還記著原本那台的 Python 位置）。語音模型（models 資料夾）不受影響，不會重新下載。")
        if args.dry_run:
            say("（--dry-run：不會刪除；正式執行時會問你要不要重建）")
        elif ask("要刪掉這個 .venv，等一下重新安裝套件嗎？(Y/N) ") == "Y":
            shutil.rmtree(VENV, ignore_errors=True)
            if VENV.exists():
                say(f"刪不掉 {VENV}（可能有程式正在用），請關掉小幫手後手動刪除這個資料夾再試。")
                return 1
            say("已刪除，接著列出要重新安裝的套件。")
        else:
            say("好的，沒有動它。小幫手需要能用的 .venv 才能開啟。")
            return 1

    gpu = has_nvidia()
    settings = {}
    if SETTINGS.exists():
        try:
            settings = json.loads(SETTINGS.read_text(encoding="utf-8"))
        except ValueError:
            settings = {}
    if args.ask_again:
        for k in ("skip_gpu", "skip_whisper", "skip_model", "skip_docs", "skip_cu", "skip_meet"):
            settings.pop(k, None)
        if settings.get("stt_backend") == "groq" and not tier_ok("whisper"):
            settings["stt_backend"] = "local"
        update_settings(**{k: False for k in ("skip_gpu", "skip_whisper", "skip_model", "skip_docs", "skip_cu", "skip_meet")},
                        **({"stt_backend": settings["stt_backend"]} if "stt_backend" in settings else {}))
    want_model = settings.get("stt_model") or ("large-v3-turbo" if gpu else "small")
    backend = settings.get("stt_backend", "local")

    need = [t for t in ("core", "whisper") if not tier_ok(t)]
    if gpu and not tier_ok("gpu") and not settings.get("skip_gpu"):
        need.append("gpu")
    if not tier_ok("docs") and not settings.get("skip_docs"):
        need.append("docs")
    # computer-use 模式預設關、預設不裝：只有在設定裡打開了才問（只有 Windows 有這個套件）
    if settings.get("cu_enabled") and IS_WINDOWS and not tier_ok("cu") and not settings.get("skip_cu"):
        need.append("cu")
    if not tier_ok("meet") and not settings.get("skip_meet"):
        need.append("meet")
    if "whisper" in need and backend == "groq" and settings.get("skip_whisper"):
        need.remove("whisper")
    need_model = backend == "local" and not model_ok(want_model) and not settings.get("skip_model")

    if not need and not need_model:
        say("\n全部都裝好了，啟動中…")
        return 0

    say(f"\n顯示卡：{gpu or '沒偵測到 NVIDIA 顯卡（語音辨識會用 CPU）'}")
    say(f"安裝位置：{APP}（只裝在這個資料夾，不改系統）")
    plan: list[str] = []
    core_set = {(p["name"], p["version"]) for p in MANIFEST["tiers"]["core"]["packages"]}
    for t in need:
        show_tier(t, core_set if t == "whisper" else set())
        if t == "core":
            if args.dry_run:
                plan.append(t); continue
            if ask("\n這是必要的部分。要安裝嗎？(Y/N) ") != "Y":
                say("\n好的，什麼都沒裝。想裝時再雙擊 start.bat。")
                return 1
            plan.append(t)
        elif t == "whisper":
            if args.dry_run:
                plan.append(t); continue
            a = ask("\n要裝本機語音轉文字嗎？選 N 的話要改用 Groq 雲端辨識（聲音會上傳）。(Y/N) ")
            if a == "Y":
                plan.append(t)
            else:
                update_settings(stt_backend="groq", skip_whisper=True)
                need_model = False
        elif t == "docs":
            if args.dry_run:
                plan.append(t); continue
            a = ask("\n要裝讀 PDF／Word 的小套件嗎？不裝的話只能讀 .pptx 和純文字。(Y/N) ")
            if a == "Y":
                plan.append(t)
            else:
                update_settings(skip_docs=True)
        elif t == "cu":
            if args.dry_run:
                plan.append(t); continue
            a = ask("\n要裝 computer-use 模式的 Excel 加速嗎？不裝也能用，只是改成看畫面點滑鼠，比較慢。(Y/N) ")
            if a == "Y":
                plan.append(t)
            else:
                update_settings(skip_cu=True)
        elif t == "meet":
            if args.dry_run:
                plan.append(t); continue
            a = ask("\n要裝會議小抄用的錄電腦聲音套件嗎？不裝的話其他功能照常，只是不能用「會議」。(Y/N) ")
            if a == "Y":
                plan.append(t)
            else:
                update_settings(skip_meet=True)
        elif t == "gpu":
            if args.dry_run:
                plan.append(t); continue
            a = ask("\n要裝顯卡加速嗎？不裝也能用，只是辨識慢一些（約 2～5 秒）。(Y/N) ")
            if a == "Y":
                plan.append(t)
            else:
                update_settings(skip_gpu=True)
                if want_model == "large-v3-turbo" and not settings.get("stt_model"):
                    want_model = "small"

    if need_model:
        show_model(want_model)
        other = "small" if want_model == "large-v3-turbo" else "large-v3-turbo"
        if args.dry_run:
            plan.append("model:" + want_model)
        else:
            a = ask(f"\n要下載這個模型嗎？Y = 下載、S = 改下載 {other}（{model_size_mb(other):.0f} MB）、N = 先不下載 ",
                    "YSN")
            if a == "S":
                want_model = other
            if a in ("Y", "S"):
                plan.append("model:" + want_model)
            else:
                update_settings(skip_model=True)

    total = sum(tier_mb(p, core_set if p == "whisper" else set()) for p in plan if not p.startswith("model:"))
    total += sum(model_size_mb(p[6:]) for p in plan if p.startswith("model:"))
    say("\n" + "-" * 64)
    say(f"即將安裝：{', '.join(plan) or '（無）'}，合計下載約 {total:,.0f} MB")
    if args.dry_run:
        say("（--dry-run：只列清單，沒有安裝任何東西）")
        return 0
    if not plan:
        return 0 if tier_ok("core") else 1
    if ask("最後確認：開始安裝？(Y/N) ") != "Y":
        say("\n好的，什麼都沒裝。")
        return 1
    try:
        make_venv(sys.executable)
        for t in INSTALL_ORDER:
            if t in plan:
                pip_install(t)
        missed = [t for t in plan if not t.startswith("model:") and t not in INSTALL_ORDER]
        if missed:   # 防呆：清單上有、卻沒有安裝步驟的組（v0.8 的 meet 就是這樣漏掉的）
            raise RuntimeError(f"安裝程式漏了這幾組的安裝步驟：{', '.join(missed)}")
        for p in plan:
            if p.startswith("model:"):
                download_model(p[6:])
                update_settings(stt_model=p[6:], stt_device="auto" if gpu else "cpu", skip_model=False)
    except (subprocess.CalledProcessError, RuntimeError, OSError, urllib.error.URLError) as e:
        say(f"\n安裝沒有完成：{e}")
        say("可以再雙擊 start.bat 重試，已裝好的部分不會重裝。")
        return 1
    say("\n安裝完成。")
    return 0 if tier_ok("core") else 1


if __name__ == "__main__":
    sys.exit(main())
