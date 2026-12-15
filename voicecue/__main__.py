import sys


def _check_skills(args):
    """python -m voicecue --check-skills [其他技能資料夾…]：不開視窗，列出讀得到的技能和問題。"""
    from voicecue import config, skills
    try:
        extra = list(config.Settings.load().skill_dirs)
    except Exception:
        extra = []
    extra += [a for a in args if a not in extra]
    print(skills.check_report(extra=extra))
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--check-skills":
        raise SystemExit(_check_skills(sys.argv[2:]))
    from voicecue.app import main
    raise SystemExit(main())
