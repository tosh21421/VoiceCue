# VoiceCue (簡報語音補充小幫手)

**Language:** English ｜ [繁體中文](README.zh-TW.md)　·　**Version:** 1.0.0

In the middle of a talk, hold **F8** and say "add more detail to the top-right part". A translucent gray box appears over that part of the slide, shows "adding notes…", and then streams a short explanation into the box line by line. The audience can see it, and you never leave the slideshow.

> **Language note:** the interface, the voice commands and the generated notes are currently in **Mandarin Chinese** (speech recognition is set to Chinese; English technical terms inside a Chinese sentence are fine). Labels in this README are given in English with the on-screen Chinese text in brackets, e.g. **Meeting** (「會議」).

![Demo](docs/preview.png)

*Demo screen. The slide content is made up.*

## Features

| Feature | What it does |
|---|---|
| One sentence, one supplement | Hold F8, speak, release. Name a place on the slide ("top right", "the chart on the lower left", "the second point") or just ask a question |
| Box first, then text | The gray box marks the spot and shows "adding notes…"; the text then fills the same box, which grows if it is too small |
| Adjustable, remembered transparency | Drag the slider on the control bar or press Ctrl+Shift+↑/↓. Higher number = more transparent |
| Dismiss or keep the box | F9 hides it; Shift+F9 keeps it on screen for discussion |
| Reads your slides | .pptx (most accurate: the box snaps to the shape), PDF, or Google Slides exported to either. With no file, it can rely on a screenshot instead |
| Searches your own folders | Add folders in settings, then say "search my folders for …" — it checks the folders first, and only goes online if needed. Reads .docx, .pdf, .md, .txt, .csv, .ipynb, .py |
| Drag and drop | Drop a slide deck or document onto the control bar |
| Automatic hotwords | Picks English terms and short titles from your slides so speech recognition mishears them less |
| Cites sources | Notes found in your folders name the file; notes found online name the website |
| Spoken or bullet style | Say "summarize" for a short spoken-style paragraph or "bullet points" for a list; or fix one style in settings, or write your own |
| Skills | `SKILL.md` files in `skills/` (same format as Claude Code skills). Say a trigger word to apply one, or set one as the default |
| Screenshot switch + red frame | Whether to send a screenshot of the projected screen — **off by default**. Toggle with the **Screenshot** button (「截圖」) or Shift+F8; while it is on, a thin red outline shows on the projected screen when you hold F8 (can be turned off) |
| Shows the model in use | The control bar shows which "brain" is actually answering, e.g. cloud · Claude, local · Ollama, cloud · OpenAI |
| computer-use mode (off by default) | Say "sort these numbers and make a chart": Claude lists a plan, you press **Start**, and it operates the mouse and keyboard with a progress bar and a red **Stop** button. Claude only |
| Meeting notes | While others talk: listens to what the PC is playing (**not your microphone**) and every 15 s lists new technical terms with a one-line plain explanation. When someone asks you a question, press Ctrl+F8; it stops after ~3 s of silence (or press again) and shows "Question / You could answer" |
| Hideable control bar | Hide it with the **Hide** button or Ctrl+F9, bring it back with Ctrl+F9 or the tray icon; it has its own transparency, separate from the gray box |

![Folder search and settings](docs/folder-search.png)

## Requirements

- **Windows 10 / 11** (the overlay and hotkeys use Windows features)
- **Python 3.12–3.14** (3.13 recommended; tick "Add python.exe to PATH" when installing)
- **A microphone**
- **One "brain" for writing the notes** (pick one in settings; only the selected one is used):
  - A signed-in [Claude Code](https://claude.com/claude-code) (default: the app calls your local `claude -p`, no key needed)
  - A Claude API key (pasted in the app's settings, stored in Windows Credential Manager, never written to a file)
  - An OpenAI API key (also stored in Credential Manager; **Load model list** lets you pick a model)
  - A local model (any OpenAI-compatible local server, e.g. LM Studio, Ollama)
  - A custom command-line program
- **An NVIDIA GPU (optional)**: makes speech recognition faster; without one it runs on the CPU

## Install

1. Download this project (green **Code** button → **Download ZIP**) and unzip it anywhere.
2. Double-click **`start.bat`**.
3. The first run lists every package and speech model it wants to download (name, size, source). **Nothing is installed until you agree.** Everything goes into this folder's `.venv` and `models`; nothing else on your PC is touched.
   - App core ≈ 116 MB, speech recognition ≈ 93 MB, PDF/Word reading < 1 MB
   - NVIDIA acceleration libraries ≈ 1.3 GB (only asked if you have an NVIDIA GPU)
   - Speech model, pick one: large-v3-turbo ≈ 1.6 GB (accurate) or small ≈ 480 MB (light)
   - Packages come from PyPI and are checked against hashes; models come from Hugging Face
4. When it finishes, the app opens and a control bar appears near the bottom of the screen. From then on, `start.bat` just starts it.

To change what is installed, double-click `setup-again.bat`. If something goes wrong, run `start.bat debug` to keep a console window open with the error messages.

## How to use

1. Click **⚙** on the control bar to open settings: choose the brain, the slide file (or drag it onto the control bar), and the screen you project on.
2. Start your slideshow.
3. **Hold F8, speak, release.** For example (spoken in Chinese):
   - "Add more detail to the top-right part" (「右上角那塊幫我補充一下」)
   - "What is this chart about?" (「這張圖在講什麼」)
   - "Search my folders for irrigation water use; if nothing, look online" (「幫我在資料夾內搜尋灌溉用水量，沒有再去網路上找」)
4. Press **F9** to dismiss, or **Shift+F9** to keep the box.

| Hotkey | Action |
|---|---|
| F8 (hold) | Speak |
| F9 | Dismiss the box |
| Shift+F9 | Keep / release the box |
| Ctrl+Shift+↑ / ↓ | Gray box more / less transparent |
| Shift+F8 | Send screenshot on / off |
| Ctrl+F9 | Hide / show the control bar |
| Ctrl+F8 | Meeting notes: start recording someone's question; press again to stop early |
| Ctrl+Shift+F8 | Meeting notes: term explanations on / off |
| (custom) | Send the next sentence to computer-use mode (set in settings; none by default) |

All hotkeys can be changed in settings.

![Control bar](docs/controlbar.png)

## Skills

A skill is a short instruction for the brain, stored at `skills/<name>/SKILL.md`:

```markdown
---
name: Key numbers
description: Pick out the key figures in this region and say what each one means
triggers: [key numbers, look at the numbers]
style: bullets   # spoken or bullets, optional
---
Tell the brain how to answer here...
```

Copy `skills/_範本/SKILL.md` (the template) and edit it, then press **Reload** (「重新讀取」) under **Style & skills** (「風格與技能」) in settings. The bundled skills and the template are written in Chinese; see [`skills/README.md`](skills/README.md) for the full format.

![features](docs/v0.6.png)

## Meeting notes

For meetings where mostly other people talk, or when someone asks you a question. Click **Meeting** (「會議」) on the control bar to open the small window.

1. Before the first use, double-click `setup-again.bat`; it asks whether to install soundcard (≈ 0.04 MB from PyPI, used to record what the PC is playing).
2. **Term notes** (「名詞小抄」): click the button in the window or press Ctrl+Shift+F8. Every 15 s the recent audio is transcribed and new technical terms are listed with a one-line explanation, about 20–30 s behind the speaker.
3. **Answer a question** (「錄問題」): press Ctrl+F8 once when the other person starts asking. It stops after ~3 s of silence (adjustable), or press again. The window shows "Question:" and "You could answer:".

Good to know:
- Only the speaker/headphone output is recorded, never your microphone, and nothing is saved to disk.
- The transcript is sent to the brain you chose. **Settings → Meeting** lets you choose a different brain; **for confidential meetings use a local model**, and check whether your company allows recording meeting audio.
- By default the window asks Windows to hide it from screen sharing, recordings and screenshots (Windows 10 2004 or later). This has not been tested in Teams; check with a colleague the first time.
- To screenshot it or let others see it, click **🔒 Hidden from capture** (「截圖看不到」) in its title bar to switch to **📷 Visible** (「截圖看得到」). It takes effect at once and is remembered.

![meeting notes](docs/v0.8.png)

![Capture button](docs/v0.8.2.png)

## computer-use mode (not installed or enabled by default)

Lets Claude operate the PC, for example with Excel open: "I don't know how to analyse these numbers — sort them and make a chart for the report."

1. Enable it under **Settings → computer-use** (or from the tray icon menu). For steadier Excel control, run `setup-again.bat`, which offers to install pywin32 (≈ 7 MB from PyPI).
2. Hold F8 and say what you want done. The app takes a screenshot, Claude lists a plan, and nothing happens until you press **Start** (「開始」).
   If you don't like the plan, hold F8 and **say only what to change** ("make it a line chart"); it re-plans using your original request and the previous steps. You can also just say "start" or "cancel".
3. A progress bar shows while it works; the red **Stop** button on the control bar, F9, or flinging the mouse to the top-left corner stops it immediately.
4. It does not save your file — check the result and save it yourself. Before touching an Excel file it saves a backup copy to `cu-backups`.

Good to know:
- Claude only (Claude Code or API key). OpenAI, local models and other command-line tools do not support this mode.
- **A screenshot of the whole screen** is sent to Anthropic at every step; close anything confidential first.
- Each step is one Claude call, so it costs more and is slower than a normal supplement. Settings can cap the number of steps and minutes.
- Claude is told not to send email, pay, delete files, type passwords, change system settings or install software. That is an instruction, not a hard block — stay at the computer while it works.

![features](docs/v0.7.png)

![revise plan](docs/v0.8.1.png)

## For AI agents (Claude Code, Copilot, etc.)

When you ask an AI assistant to install, configure or write skills for this app, have it read [`AGENTS.md`](AGENTS.md) first (`CLAUDE.md` points to it). It covers the install rules (you must see the download list and agree yourself), the folder layout, settings fields, the skill format, troubleshooting and running the tests. AGENTS.md is written in Chinese; current AI assistants read it fine.

## Privacy: what leaves your PC

| Data | Where it goes |
|---|---|
| Your voice | Recognised on your PC only by default. Sent to Groq only if you switch to Groq cloud recognition in settings |
| Recognised text, slide text, snippets found in your folders, and (if the screenshot switch is on) a screenshot of the projected screen | Sent to the brain you chose: Claude (Claude Code or API) → Anthropic; OpenAI → OpenAI; a local model stays on your PC |
| Meeting notes (only when you press the button) | PC audio is transcribed on your PC; the text goes to the brain chosen under **Meeting** (a local model keeps it on your PC). Your microphone is never recorded |
| computer-use mode (only when enabled) | A full-screen screenshot and what you said, at every step, to Anthropic |
| Your slide files and folder files themselves | Never sent whole — only the relevant snippets |
| API keys | Stored in Windows Credential Manager, not in the settings file |
| `settings.json` and `voicecue.log` | Stay on your PC. They may contain your file paths and what you said; `.gitignore` already excludes them |

If your slides are confidential, use a local model as the brain, or make sure your company allows sending them to Anthropic.

## FAQ

**Do I need PowerPoint installed?** No. The app reads .pptx files directly; for Google Slides, download the deck as .pptx or PDF.

**Does it work offline?** Speech recognition is fully offline. With a local model as the brain the whole thing is offline; Claude needs internet.

**The box is in the wrong place?** .pptx is the most accurate. With PDF or screenshot only, be more specific ("the chart in the top right"). Also make sure the right projection screen is selected in settings.

**Technical terms keep being misheard?** Add them under **Speech** (「語音」) in settings, or keep "automatically add English terms from the slides" ticked.

**Can I copy an installed folder to another PC?** Yes, copy the whole folder. The app notices that `.venv` came from another machine and asks whether to rebuild it (models don't need to be downloaded again).

**How fast is it?** Measured from releasing F8 to the finished note: about 3–7 s; first characters after about 1.5–5.7 s, depending on the brain and the network.

## Development

```
python -m venv .venv
.venv\Scripts\pip install -r install\requirements-core.txt -r install\requirements-whisper.txt -r install\requirements-docs.txt pytest
.venv\Scripts\python -m pytest -q tests
```

The slides and documents used by the tests are made-up examples.

## Version history

- **1.0.0** (2026-12-14): first public release. Everything in this README is included. It was developed privately as v0.1 to v0.8.2 before going public.

## License

Released under the [MIT License](LICENSE).

Third-party packages are installed from PyPI by `start.bat` and are not included in this project; each keeps its own license (e.g. PySide6 and pynput are LGPL, faster-whisper is MIT). The faster-whisper large-v3-turbo / small speech models are MIT licensed.
