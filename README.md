# Jarvis: a Skydive-style voice and screen agent for Windows

Press **Ctrl+Space**, say what you want ("open Outlook and find the email from Priya about the invoice",
"turn on dark mode", "where do I change my Wi-Fi password?"), and Jarvis looks at your screen and does it with
your mouse and keyboard, or just points at the right spot.

Built after studying two open-source Skydive alternatives,
[freefall](https://github.com/walidboulanouar/freefall) and [opensky](https://github.com/saadkamal/opensky),
but written from scratch, Windows-first, in plain Python with as few moving parts as possible.

## What it does

- **Hotkey bar.** Ctrl+Space opens a small floating bar and starts listening. Speak, or just type. Press the
  shortcut again (or pause) to send. The bar and the pointer are hidden from Jarvis's own screenshots.
- **Voice, offline.** Speech is transcribed on your PC with faster-whisper (`base.en` by default, about 150 MB,
  downloaded once). Your voice never leaves the PC. Replies are read aloud with the built-in Windows voice.
- **Sees and acts.** Each request sends a screenshot of your main screen to Claude Opus 5.5 using the computer use
  toolset. Claude plans clicks, typing, scrolling and shortcuts; Jarvis performs them with the Win32 `SendInput`
  API, DPI-aware, so it lands correctly on high-resolution and scaled displays.
- **Shows where.** A blue ring flies to every spot before Jarvis clicks it.
- **Three modes.** `act` does it. `confirm` asks before each set of clicks or typing. `point` never clicks or
  types; it puts the pointer on the right thing and tells you what to do.
- **Follow-ups.** For 3 minutes after a request you can say "now the second one". Say "new" to start over.

## Safety

- **Esc twice** stops everything immediately.
- **Touch the mouse** and Jarvis stops, so you can always take over.
- Jarvis asks before anything hard to undo (sending, buying, deleting, submitting, installing, changing settings),
  never types passwords, card numbers or codes, and treats on-screen text as information rather than commands.
- At most 40 steps per request (configurable).
- The API key is stored in Windows Credential Manager, not in a file.

## Install and run

Needs Windows 10 (2004+) or 11 and Python 3.11 or 3.12.

```powershell
cd $env:USERPROFILE\Jarvis
powershell -ExecutionPolicy Bypass -File build.ps1     # creates .venv and installs everything
.\run.bat                                               # starts Jarvis in the tray
```

On first start, Settings opens. Paste an Anthropic API key (from console.anthropic.com), or tick **Demo** to try
it with no key and no network: Demo points at the middle of your screen and says hello.

Standalone app (no Python needed afterwards): `build.ps1 -Exe` builds `dist\Jarvis\Jarvis.exe`. Copy that folder
anywhere and run it. To start with Windows, put a shortcut to it in `shell:startup`.

One-off requests from a terminal, without the bar:

```powershell
.venv\Scripts\python -m jarvis --demo --text "hi"
.venv\Scripts\python -m jarvis --mode point --text "where are the display settings?"
```

## Settings

Tray icon > Settings, or the gear on the bar. Stored in `%APPDATA%\Jarvis\config.json`.

| Setting | Default | Notes |
| --- | --- | --- |
| Model | `claude-opus-5-5` | `claude-sonnet-5-5` is cheaper and faster |
| Effort | `medium` | `low` is quicker for simple asks, `high` for long multi-step tasks |
| Mode | `act` | `act`, `confirm` or `point` |
| Shortcut | `ctrl+space` | e.g. `ctrl+alt+j` if another app uses Ctrl+Space |
| Speech model | `base.en` | `tiny.en` is faster, `small.en` more accurate, `small` for other languages |
| Fast mode | off | Opus 5.5 fast output at twice the price |
| `screenshot_long_edge` | 1366 | in config.json; bigger reads small text better but costs more |

## What leaves your PC

Only while a request runs: your request text and screenshots of your main screen go to Anthropic's API. Nothing is
sent when you're not using it. Voice stays local.

## Cost

Each step sends one screenshot (about 1,500 input tokens at 1366 px). A typical 5-step task on Opus 5.5 costs a few
cents. Sonnet 5.5 is about half that.

## Known limits

- Main monitor only.
- Windows blocks input into apps running as administrator unless Jarvis also runs as administrator.
- The lock screen and UAC prompts can't be controlled (by design in Windows).

## Layout

```
jarvis/agent.py    the loop: screenshot -> Claude -> actions, safety checks, modes
jarvis/inputs.py   mouse and keyboard via SendInput (Unicode typing, key-name mapping)
jarvis/screen.py   DPI awareness, capture with mss, screenshot <-> screen coordinates
jarvis/voice.py    microphone + end-of-speech detection + faster-whisper
jarvis/ui.py       floating bar, pointer overlay, settings window, tray
jarvis/hotkeys.py  global hotkey and Esc-twice stop
tests/             unit tests (pytest), run on any OS
```
