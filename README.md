# Jarvis: a Skydive-style voice and screen agent for Windows

Press **Ctrl+Space**, say what you want ("open Outlook and find the email from Priya about the invoice",
"turn on dark mode", "where do I change my Wi-Fi password?"), and Jarvis looks at your screen and does it with
your mouse and keyboard, or just points at the right spot.

Built after studying two open-source Skydive alternatives,
[freefall](https://github.com/walidboulanouar/freefall) and [opensky](https://github.com/saadkamal/opensky),
but written from scratch, Windows-first, in plain Python with as few moving parts as possible.

For how Jarvis is built, which models it uses and where it keeps its data, see
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## What it does

- **Jarvis avatar.** A small animated arc-reactor orb floats on your desktop. It breathes when idle, follows your
  voice while listening, spins while working, pulses while speaking and shows a badge with the number of running
  tasks. Click it to open the panel, drag it anywhere, double-click to talk, right-click for a menu.
  The small mic beside the orb lets you talk without opening the panel: click it, speak, click again
  (or just stop talking). What Jarvis heard and its answer appear in a bubble above the orb.
- **Panel.** A HUD-style chat panel with a transcript, a live task list, mode chips (Chat, Act, Confirm, Point) and a
  model picker. Drag it by the header; minimize it back to the avatar, or expand it for a bigger view.
- **Hotkey.** Ctrl+Space (changeable) opens the panel and starts listening. Speak, or just type.
- **Up to 8 tasks at once.** One message is one task, however long it is (Shift+Enter adds a new line). To start
  several tasks at once, put a line of just `---` between them, or ask while something is running. Tasks think in parallel and take turns on the mouse and keyboard; a task is never allowed to click
  based on a screenshot that another task has since changed.
- **Chat mode.** Pick **Chat** in the panel to just talk, like a normal chat app: Jarvis answers in the panel
  and never touches your PC. Replies stream in as they are written, with headings, lists, bold, code and links.
  Each reply has a ⧉ Copy link, Ctrl+C copies a selection, and right-click copies the whole chat. **New chat**
  starts over; 🕘 in the header reopens one of your last 15 chats (saved in `%APPDATA%\Jarvis\chats`).
- **Attachments.** Give Jarvis pictures, screenshots and documents: 📎 to pick files, 📷 for a screenshot of your
  screen, Ctrl+V to paste a copied picture or files, or drag files onto the panel. Pictures (PNG, JPG, GIF, WebP,
  BMP), PDF, Word (.docx), Excel (.xlsx), PowerPoint (.pptx) and text or code files work; up to 10 files of 25 MB
  each. In Chat they are what you talk about; in Act mode they go with the task (for example "fill this form using
  the attached PDF"), and you can also attach files while steering a running task.
- **Google Gemini's free tier.** Settings > AI > Use > **Google Gemini free tier**, with a free key from
  [Google AI Studio](https://aistudio.google.com/apikey) pasted into Settings (kept in Windows Credential Manager).
  Privacy: on the free tier Google may use what Jarvis sends, including screenshots, to improve its products, so
  don't use it with private things on screen. Jarvis never falls back to Gemini by itself. The free tier has
  per-minute and per-day limits, and Jarvis says so when you hit one.
- **Run on the NPU.** On Ryzen AI laptops, Settings > AI > Run it with > **FastFlowLM (NPU)** runs the local model
  on the NPU, so your graphics stay free. Install [FastFlowLM](https://github.com/ROCm/FastFlowLM), run
  `flm pull qwen3vl-it:4b` once, and Jarvis starts its server when it needs it.
- **Memory.** Jarvis remembers facts and preferences between tasks and chats. Say “remember that I use
  Chrome for work”, “forget the Chrome thing” or “what do you remember?”. It also learns as it works: when it
  notices something lasting (where something is, a name you use), it keeps a short note and tells you
  (“🧠 Remembered: …”). See and edit everything under 🧠 in the panel header. Passwords and codes are never kept.
- **Skills.** After a task, say “save that as a skill called check my inbox”. Next time, just say “check my
  inbox” (or “use the inbox skill”) and Jarvis follows the saved steps instead of working them out again. Skills
  are plain text files you can edit under 🧠 > Skills.
- **Auto compaction.** Long tasks and chats don't lose the thread: the earlier part is summarised instead of
  dropped (on Claude, the API's compaction; on the local model, a summary of the steps so far).
- **Pick a character** for the floating avatar: Arc orb, Snowy owl, Little robot, Pup, Moon cat, Fox, Little ghost or Rune ring (Settings > Appearance). Each blinks, looks around while working and talks when it speaks.
- **Pick your local model from a list** of what LM Studio or Ollama has downloaded (Settings > AI, or the model menu in the panel footer).
- **See what it is thinking, step by step.** Each task's card in the panel lists its steps as they happen: the
  numbered reasoning for the step, then → each action under it, and ⚠ anything that failed. Finished tasks fold
  their steps away; click the task to open them. With the panel closed, the bubble by the character shows the
  current step's reasoning and action. Turn it off with "💭 Thinking" in the footer.
- **Keep using your PC while Jarvis works.** Jarvis shows its own pointer and only borrows yours for about
  50 ms per click or scroll, then puts it back. Moving your mouse doesn't pause it. If you're working in another
  window, Jarvis gives that window the keyboard back after each click, and waits for a pause in your typing
  before it types into its own window. It never clicks while you hold a mouse button. Hovering and dragging still
  move your real pointer. Turn this off in Settings > General ("Let me keep using the mouse while Jarvis works").
  Tip: with two screens, keep working on the second one; Jarvis works on the main screen.
- **Resize the panel** by dragging any edge or corner. It remembers the size. The title bar has the usual
  minimize, maximize and close buttons. Close quits Jarvis, and asks first if tasks are still running.
- **Interface size** (Settings > Appearance) makes everything smaller or bigger. Jarvis already follows the
  scaling of the screen it sits on.
- **Steer or stop a running task.** While a task runs, what you type or say goes to it ("use Chrome instead",
  "skip that step") and it uses that at its next step. Pick **+ New task** above the box to start something else
  instead. Stop with the red **Stop** button in the panel or in the bubble by the orb, by saying "stop", or with
  Esc twice.
- **Repeat a task.** Say "every 10 minutes, check my inbox", "repeat 5 times: refresh the page" or "take a
  screenshot over and over". Repeats show in the task list with the run count and the next run. Stop them with ■,
  "stop repeating", or Esc twice. They last while Jarvis is running, at most every 10 seconds.
- **Themes.** Six colour themes (Arc Reactor, Mark III, Vibranium, Emerald, Solar, Stealth), each in dark and
  light, or follow Windows.
- **Screen sharing.** By default Jarvis is invisible to Teams, Zoom, Meet and screen recorders. Turn on "Show
  Jarvis in screen shares" to let viewers see it. Either way Jarvis hides itself from its own screenshots.
- **Voice, offline in.** Speech is transcribed on your PC with faster-whisper. Your voice never leaves the PC.
- **Natural voice out.** 16 Microsoft neural voices (Ryan, British, is the default "Jarvis" voice) with speed and
  pitch, or the offline Windows voices.
- **Personal.** Tell Jarvis your name and pick a personality: butler, friendly or concise.
- **Models.** Opus 5.5 (default), Sonnet 5.5, Haiku 5.5, Fable 5.2 or Opus 5, plus effort and fast mode.
- **Sees and acts.** Each step sends a screenshot of your main screen to Claude using the computer use toolset.
  Jarvis performs the clicks and typing with the Win32 `SendInput` API, DPI-aware.
- **Follow-ups.** For 3 minutes after a request you can say "now the second one". Type "new" to start over.

## Safety

- **Esc twice** stops everything immediately.
- **Touch the mouse** and Jarvis pauses until you let go of it for 3 seconds, then carries on. Esc twice, the ■ Stop button or saying "stop" ends the task.
- Jarvis asks before anything hard to undo (sending, buying, deleting, submitting, installing, changing settings),
  never types passwords, card numbers or codes, and treats on-screen text as information rather than commands.
- At most 40 steps per request (configurable).
- The API key is stored in Windows Credential Manager, not in a file.

## Install and run

**Just want to use it?** Download the zip from the Releases page and follow
[docs/INSTALL.md](docs/INSTALL.md). No Python needed.

To run from source:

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

| Tab | What you can change |
| --- | --- |
| General | your name, personality, mode, shortcut, follow-up window, start with Windows |
| Appearance | theme, dark/light/system, avatar size, panel opacity, open expanded, show in screen shares |
| Voice | microphone on/off, speech recognition model, read replies aloud, natural or Windows voice, voice, speed, pitch, preview |
| AI | API key, Claude or local model (or Claude with local fallback), Claude model, local model and Ollama address, effort, fast mode, tasks at once (1-8), max steps per task, screenshot detail, demo |
| Privacy | what leaves your PC, open the data folder |

## Free local model (no API key, no credits)

Jarvis can also run on a vision model on your own PC, in [LM Studio](https://lmstudio.ai) or
[Ollama](https://ollama.com). It's free, and your screen
never leaves the PC. Small local models are much weaker than Claude at clicking the right thing, so they're best for
questions about your screen and simple tasks.

```powershell
lms get qwen/qwen3-vl-4b             # LM Studio (about 3.2 GB), then start its server: lms server start
ollama pull qwen3-vl:4b-instruct     # or Ollama (about 3.3 GB)
```

Both run on the GPU, including AMD integrated graphics. On a Radeon 880M, LM Studio (Vulkan) was about 30% faster
than Ollama with the same model. Pick which one Jarvis uses in **Settings > AI > Local model > Run it with**.

In **Settings > AI > Use**, pick one of:

- **Claude, or the local model if Claude can't be used** (default). If Claude says you're out of credits, the key is
  refused or there's no connection, the task runs on the local model instead, and Jarvis keeps using it for 15
  minutes before trying Claude again.
- **Claude only.**
- **Local model only.** You can also pick it from the model menu at the bottom of the panel.

From a terminal: `python -m jarvis --local --mode point --text "where is the Start button?"`


**Making the local model faster.** Most of each step is the model reading the screenshot, so:
- Keep only one model loaded in LM Studio. Two loaded models share your graphics memory and every step slows
  down (Jarvis warns you when it sees extra ones).
- Use a small vision model. A large one such as a 35B model is many times slower per step on integrated
  graphics. Qwen3-VL 4B is the default; Qwen3-VL 2B was about twice as fast in opensky's tests and still pointed accurately.
- Settings > AI > Local screenshot size: Small (640) is fastest, Medium (768) is the default.
- Jarvis now sends JPEG screenshots and lets the model do several actions per step (click, type, Enter).
## What leaves your PC

Only while a request runs: your request text, any files you attach, and (in Act, Confirm and Point modes)
screenshots of your main screen go to Anthropic's API (or stay on your PC when the local model runs the task).
Chat mode sends no screenshots. Nothing is
sent when you're not using it. Your voice stays local. With the natural voice on, the reply text (never your voice
or screen) goes to Microsoft's speech service to be read aloud.

**API key:** Jarvis needs a Claude Console API key, which starts with `sk-ant-api`. Create one at
console.anthropic.com > API Keys. Keys from a claude.ai or Claude Code sign-in don't work here.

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
jarvis/ui.py       app wiring: panel, pointer overlay, tray, hotkey, voice
jarvis/avatar.py   the animated arc-reactor avatar
jarvis/chat_agent.py  Chat mode: streaming answers, history, local fallback
jarvis/attachments.py reads pictures, PDFs, Office and text files
jarvis/richtext.py Markdown in the panel
jarvis/memory.py   memory notes, [remember: ...] markers, memory commands
jarvis/skills.py   saved skills: create from a task, match by name, use
jarvis/memory_ui.py the Memory & skills window
jarvis/settings_ui.py  tabbed settings window
jarvis/theme.py    colour themes, dark and light
jarvis/tasks.py    up to 8 tasks in parallel
jarvis/desktop.py  the shared mouse/keyboard: turn-taking and stale-screen checks
jarvis/speech.py   natural (neural) and Windows voices
jarvis/hotkeys.py  global hotkey and Esc-twice stop
tests/             unit tests (pytest), run on any OS
```
