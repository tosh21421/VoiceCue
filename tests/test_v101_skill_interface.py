"""1.0.1 技能接口：其他技能資料夾、匯入技能（資料夾／整包／zip／md）、--check-skills。"""
import subprocess
import sys
import zipfile
from pathlib import Path

from voicecue import config, skills

STD = """---
name: pdf-review
description: Review a PDF and list problems. Use when the user asks to check a document.
allowed-tools: Read, Bash
---
Read the document and list the three biggest problems.
"""

OURS = """---
name: 客戶簡報
description: 講給客戶聽
triggers: [客戶模式]
style: spoken
---
語氣客氣，少用內部代號。
"""


def _skill(folder: Path, name: str, text: str, extra=()):
    d = folder / name
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(text, encoding="utf-8")
    for rel, body in extra:
        f = d / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(body, encoding="utf-8")
    return d


def test_standard_skill_loads_and_ignores_unknown_fields(tmp_path):
    _skill(tmp_path, "pdf-review", STD)
    found, problems = skills.load_skills(tmp_path)
    assert not problems and len(found) == 1
    sk = found[0]
    assert sk.name == "pdf-review" and sk.triggers == ["pdf-review"] and sk.auto_triggers
    assert "allowed" not in sk.body and sk.body.startswith("Read the document")


def test_extra_folders_load_after_own_and_own_wins(tmp_path):
    own, team = tmp_path / "own", tmp_path / "team"
    _skill(own, "客戶簡報", OURS)
    _skill(team, "客戶簡報", OURS.replace("語氣客氣", "團隊版"))
    _skill(team, "pdf-review", STD)
    found, problems = skills.load_skills(own, [str(team), str(tmp_path / "missing")])
    names = [s.name for s in found]
    assert names == ["客戶簡報", "pdf-review"]
    assert "語氣客氣" in found[0].body and found[1].source == str(team)
    assert any("名字重複" in p for p in problems) and any("找不到這個技能資料夾" in p for p in problems)


def test_import_single_folder_copies_only_markdown(tmp_path):
    src = _skill(tmp_path / "src", "pdf-review", STD, [("reference.md", "# ref"), ("scripts/run.py", "print(1)")])
    (src / "run.bat").write_text("echo hi", encoding="utf-8")
    dest = tmp_path / "skills"
    names, problems = skills.import_skills(src, dest)
    assert names == ["pdf-review"]
    got = sorted(p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file())
    assert got == ["pdf-review/SKILL.md", "pdf-review/reference.md"]
    assert any("沒有寫 triggers" in p for p in problems)


def test_import_pack_and_name_collision(tmp_path):
    pack = tmp_path / "pack"
    _skill(pack, "客戶簡報", OURS)
    _skill(pack, "pdf-review", STD)
    dest = tmp_path / "skills"
    _skill(dest, "客戶簡報", OURS)
    names, _ = skills.import_skills(pack, dest)
    assert sorted(names) == sorted(["客戶簡報", "pdf-review"])
    assert (dest / "客戶簡報 (2)" / "SKILL.md").is_file()
    found, problems = skills.load_skills(dest)
    assert len(found) == 2 and any("名字重複" in p for p in problems)


def test_import_zip_rejects_unsafe_paths(tmp_path):
    z = tmp_path / "s.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("mytools/數字重點/SKILL.md", OURS.replace("客戶簡報", "數字重點2"))
        zf.writestr("mytools/數字重點/notes.md", "附註")
        zf.writestr("../evil/SKILL.md", OURS)
        zf.writestr("mytools/數字重點/tool.exe", "MZ")
        zf.writestr("__MACOSX/x/SKILL.md", OURS)
    dest = tmp_path / "skills"
    names, problems = skills.import_skills(z, dest)
    assert names == ["數字重點2"]
    got = sorted(p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file())
    assert got == ["數字重點/SKILL.md", "數字重點/notes.md"]
    assert not (tmp_path / "evil").exists()


def test_import_md_and_errors(tmp_path):
    md = tmp_path / "會議用語.md"
    md.write_text(OURS.replace("客戶簡報", "會議用語"), encoding="utf-8")
    dest = tmp_path / "skills"
    assert skills.import_skills(md, dest)[0] == ["會議用語"]
    assert (dest / "會議用語" / "SKILL.md").is_file()
    empty = tmp_path / "empty"; empty.mkdir(); (empty / "readme.md").write_text("x", encoding="utf-8")
    assert "沒有 SKILL.md" in skills.import_skills(empty, dest)[1][0]
    assert skills.import_skills(tmp_path / "nope", dest)[0] == []
    txt = tmp_path / "a.txt"; txt.write_text("x", encoding="utf-8")
    assert "只能匯入" in skills.import_skills(txt, dest)[1][0]


def test_check_report_and_cli(tmp_path, monkeypatch):
    team = tmp_path / "team"
    _skill(team, "pdf-review", STD)
    text = skills.check_report(tmp_path / "none", [str(team)])
    assert "讀到 1 個技能" in text and "沒寫 triggers" in text
    root = Path(skills.__file__).resolve().parent.parent
    env = {"VOICECUE_HOME_OVERRIDE": str(tmp_path / "home"), "PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin"}
    out = subprocess.run([sys.executable, "-m", "voicecue", "--check-skills", str(team)], cwd=root,
                         capture_output=True, text=True, encoding="utf-8", env=env, timeout=60)
    assert out.returncode == 0, out.stderr
    assert "pdf-review" in out.stdout


def test_settings_dialog_skill_dirs_and_import(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "settings.json")
    from voicecue.settings_dialog import SettingsDialog
    team = tmp_path / "team"
    _skill(team, "pdf-review", STD)
    s = config.Settings.load()
    s.skill_dirs = [str(team)]
    own = tmp_path / "own"; own.mkdir()
    d = SettingsDialog(s, ["1. 螢幕"], [], skills_dir=own)
    assert [sk.name for sk in d.skills] == ["pdf-review"]
    assert "來自 team" in d.skill_info.text()
    src = _skill(tmp_path / "src", "客戶簡報", OURS)
    names, _ = d.import_skill_from(str(src), quiet=True)
    assert names == ["客戶簡報"] and {sk.name for sk in d.skills} == {"pdf-review", "客戶簡報"}
    d._save()
    s2 = config.Settings.load()
    assert s2.skill_dirs == [str(team)]
