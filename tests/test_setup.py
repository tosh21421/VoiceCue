import shutil
import sys
from pathlib import Path

APP = Path(__file__).resolve().parent.parent


def test_setup_dry_run_lists_everything(tmp_path, capsys):
    dst = tmp_path / "app"
    shutil.copytree(APP / "install", dst / "install")
    sys.path.insert(0, str(dst / "install"))
    try:
        import importlib
        import setup_env
        importlib.reload(setup_env)
        assert setup_env.main(["--dry-run"]) == 0
    finally:
        sys.path.pop(0)
    out = capsys.readouterr().out
    assert "pyside6-essentials" in out and "faster-whisper" in out and "huggingface.co" in out
    assert "沒有安裝任何東西" in out
    assert not (dst / ".venv").exists() and not (dst / "models").exists()


def test_requirements_are_hash_pinned():
    for t in ("core", "whisper", "gpu", "docs", "cu", "meet"):
        txt = (APP / "install" / f"requirements-{t}.txt").read_text()
        pkgs = [l for l in txt.splitlines() if l and not l.startswith((" ", "#"))]
        assert pkgs and all("==" in l for l in pkgs)
        assert txt.count("--hash=sha256:") >= len(pkgs)


def test_copied_venv_is_detected_and_rebuilt_only_on_yes(tmp_path, capsys, monkeypatch):
    """整個資料夾從別台電腦複製過來：.venv 跑不動 → 問要不要重建；按 N 不動、按 Y 才刪。"""
    import os
    dst = tmp_path / "app"
    shutil.copytree(APP / "install", dst / "install")
    venv = dst / ".venv"
    py = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    py.parent.mkdir(parents=True)
    py.write_text("#!/nonexistent/python-from-other-pc\n")
    py.chmod(0o755)
    (venv / "voicecue-core.ok").write_text("x")
    sys.path.insert(0, str(dst / "install"))
    try:
        import importlib
        import setup_env
        importlib.reload(setup_env)
        assert setup_env.venv_broken()
        monkeypatch.setattr(setup_env, "ask", lambda *a, **k: "N")
        assert setup_env.main([]) == 1 and py.exists()
        assert "跑不動" in capsys.readouterr().out
        answers = iter(["Y", "N"])                       # Y = 刪掉重建；N = 接著的必要套件先不裝
        monkeypatch.setattr(setup_env, "ask", lambda *a, **k: next(answers))
        assert setup_env.main([]) == 1
        assert not venv.exists()
        out = capsys.readouterr().out
        assert "已刪除" in out and "什麼都沒裝" in out
    finally:
        sys.path.pop(0)


def test_requirements_are_plain_ascii():
    # pip 在中文 Windows 用 cp950 讀清單，非 ASCII 字會讓安裝失敗（12/14 另一台電腦實際遇到）
    for f in (APP / "install").glob("requirements-*.txt"):
        f.read_bytes().decode("ascii")


def _dry_run(tmp_path, capsys, monkeypatch, settings: dict, nt: bool):
    import importlib
    import json
    dst = tmp_path / "app"
    shutil.copytree(APP / "install", dst / "install")
    (dst / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
    sys.path.insert(0, str(dst / "install"))
    try:
        import setup_env
        importlib.reload(setup_env)
        monkeypatch.setattr(setup_env, "SETTINGS", dst / "settings.json")
        if nt:
            monkeypatch.setattr(setup_env, "IS_WINDOWS", True)
        assert setup_env.main(["--dry-run"]) == 0
    finally:
        sys.path.pop(0)
    return capsys.readouterr().out


def test_cu_tier_only_listed_when_enabled(tmp_path, capsys, monkeypatch):
    out = _dry_run(tmp_path, capsys, monkeypatch, {}, nt=True)
    import re
    cu_row = re.compile(r"pywin32\s+312")
    assert not cu_row.search(out)                                # computer-use 預設關：不列、不裝
    out = _dry_run(tmp_path / "b", capsys, monkeypatch, {"cu_enabled": True}, nt=True)
    assert cu_row.search(out)
    out = _dry_run(tmp_path / "c", capsys, monkeypatch, {"cu_enabled": True, "skip_cu": True}, nt=True)
    assert not cu_row.search(out)                                 # 選過「先不裝」就不再問
