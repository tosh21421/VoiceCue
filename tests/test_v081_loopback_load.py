"""v0.8.1：錄電腦聲音的套件載入失敗時講清楚原因；避開 soundcard 的 COM 已初始化問題。"""
import sys
import threading
import types

from voicecue import loopback


class _Finder:
    """假的 soundcard：在指定的執行緒載入時丟 COM 錯誤，其他執行緒正常。"""
    def __init__(self, bad_threads, err=None):
        self.bad = bad_threads
        self.err = err

    def find_spec(self, name, path=None, target=None):
        if name != "soundcard":
            return None
        import importlib.machinery as m
        return m.ModuleSpec(name, self)

    def create_module(self, spec):
        if threading.current_thread() in self.bad:
            raise self.err or RuntimeError("Error 0x100000001")
        mod = types.ModuleType("soundcard")
        mod.all_speakers = lambda: [types.SimpleNamespace(name="喇叭 A")]
        return mod

    def exec_module(self, mod):
        pass


def _install(monkeypatch, finder):
    monkeypatch.delitem(sys.modules, "soundcard", raising=False)
    monkeypatch.setattr(sys, "meta_path", [finder] + sys.meta_path)


def test_com_bug_retried_on_fresh_thread(monkeypatch):
    _install(monkeypatch, _Finder({threading.current_thread()}))
    sc = loopback.import_soundcard()
    assert sc.all_speakers()[0].name == "喇叭 A"
    assert loopback.available() and loopback.status_text() == "已安裝。"
    assert loopback.list_output_devices() == ["喇叭 A"]


def test_not_installed_message(monkeypatch):
    monkeypatch.delitem(sys.modules, "soundcard", raising=False)
    monkeypatch.setattr(loopback, "installed", lambda: False)

    class NoMod:
        def find_spec(self, name, path=None, target=None):
            if name == "soundcard":
                raise ModuleNotFoundError("No module named 'soundcard'", name="soundcard")
    monkeypatch.setattr(sys, "meta_path", [NoMod()] + sys.meta_path)
    assert not loopback.available()
    assert loopback.status_text().startswith("沒安裝")
    e = ModuleNotFoundError("No module named 'soundcard'", name="soundcard")
    assert loopback._friendly(e).startswith("還沒裝")


def test_installed_but_broken_shows_reason(monkeypatch):
    err = ImportError("DLL load failed while importing _cffi_backend")
    _install(monkeypatch, _Finder({threading.current_thread()}, err))
    monkeypatch.setattr(loopback, "installed", lambda: True)
    assert not loopback.available()
    t = loopback.status_text()
    assert "載不起來" in t and "_cffi_backend" in t and "voicecue.log" in t
    f = loopback._friendly(err)
    assert "載不起來" in f and not f.startswith("還沒裝")
    assert "載不起來" in loopback._friendly(RuntimeError("Error 0x100000001"))
    assert loopback._friendly(RuntimeError("裝置被拔掉")).startswith("錄不到電腦的聲音")


def test_setup_meet_tier_needs_package_files(tmp_path, monkeypatch):
    import importlib
    from pathlib import Path
    sys.path.insert(0, str(Path(loopback.__file__).resolve().parents[1] / "install"))
    import setup_env
    importlib.reload(setup_env)
    venv = tmp_path / ".venv"
    monkeypatch.setattr(setup_env, "VENV", venv)
    py = setup_env.venv_python()
    py.parent.mkdir(parents=True)
    py.write_text("")
    setup_env.marker("meet").write_text(setup_env.req_hash("meet"))
    assert not setup_env.tier_ok("meet")                   # 記號在、套件不在 → 要重裝
    pkg = venv / "Lib" / "site-packages" / "soundcard"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    assert setup_env.tier_ok("meet")


def test_setup_really_installs_every_tier_answered_yes(tmp_path, monkeypatch, capsys):
    """v0.8 的漏洞：問了「會議小抄」、使用者按 Y，最後卻沒有真的裝（安裝迴圈少了 meet）。"""
    import importlib
    import shutil
    from pathlib import Path
    src = Path(loopback.__file__).resolve().parents[1] / "install"
    dst = tmp_path / "app"
    shutil.copytree(src, dst / "install")
    sys.path.insert(0, str(dst / "install"))
    try:
        import setup_env
        importlib.reload(setup_env)
        assert set(setup_env.INSTALL_ORDER) == set(setup_env.MANIFEST["tiers"])   # 每一組都有安裝步驟
        installed = []
        monkeypatch.setattr(setup_env, "make_venv", lambda base: None)
        monkeypatch.setattr(setup_env, "pip_install", lambda t: installed.append(t))
        monkeypatch.setattr(setup_env, "venv_broken", lambda: False)
        monkeypatch.setattr(setup_env, "has_nvidia", lambda: "")
        monkeypatch.setattr(setup_env, "ask", lambda *a, **k: "N" if "模型" in a[0] else "Y")
        monkeypatch.setattr(setup_env, "tier_ok", lambda t: t == "core" and bool(installed))
        setup_env.main([])
        assert "meet" in installed and "docs" in installed and "whisper" in installed
    finally:
        sys.path.pop(0)
