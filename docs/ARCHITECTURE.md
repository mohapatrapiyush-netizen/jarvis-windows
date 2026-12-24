# Jarvis architecture

Jarvis is a voice and screen agent for Windows 11. You ask it something by voice or text. It looks at your
screen, decides what to do with Claude, and does it with the real mouse and keyboard. Then it tells you what it
did, out loud if you want.

It is a single Python 3.11 desktop app (tkinter UI) with no server of its own. The only network calls are to the
Anthropic API (the agent), Microsoft's speech service (the natural voices, optional) and, once, Hugging Face (to
download the speech recognition model).

## The big picture

```mermaid
flowchart LR
    subgraph PC["Your Windows PC"]
        Mic["Microphone"] --> Voice["voice.py<br/>faster-whisper base.en<br/>(offline)"]
        Voice -->|text| UI
        Keys["Typed text / hotkey"] --> UI["ui.py<br/>avatar orb, mic, bubble,<br/>panel, tray"]
        UI -->|one task per request| Tasks["tasks.py<br/>TaskManager (up to 8)"]
        Tasks --> Agent["agent.py<br/>agent loop per task"]
        Agent --> Desktop["desktop.py<br/>shared mouse/keyboard lock"]
        Desktop --> Inputs["inputs.py<br/>Win32 SendInput"]
        Agent --> Screen["screen.py<br/>mss screenshots + scaling"]
        Agent -->|reply text| Speech["speech.py<br/>Speaker"]
        Speech --> Speakers["Speakers"]
    end
    Agent <-->|screenshots + request,<br/>actions back| Claude["Anthropic API<br/>Claude Opus 5.5 (default)<br/>computer use toolset"]
    Speech -->|reply text| Edge["Microsoft Edge neural TTS<br/>(natural voices only)"]
    Voice -.->|first use only| HF["Hugging Face<br/>model download"]
```

## What happens when you ask for something

```mermaid
sequenceDiagram
    participant You
    participant UI as ui.py
    participant TM as TaskManager
    participant A as Agent
    participant C as Claude API
    participant D as Desktop (mouse/keyboard)
    You->>UI: speak (mic) or type
    UI->>UI: faster-whisper turns speech into text (on this PC)
    UI->>TM: submit(text)
    TM->>A: start a task thread
    A->>A: screenshot of the primary monitor (Jarvis windows hidden from it)
    A->>C: system prompt + request + screenshot
    loop until Claude stops asking for actions
        C-->>A: computer actions (click, type, key, scroll, zoom, screenshot…)
        A->>D: take the turn lock, check the screen hasn't changed
        D->>D: SendInput mouse/keyboard, glide the pointer
        A->>C: results + new screenshot
    end
    C-->>A: short final answer
    A-->>UI: done, reply text
    UI-->>You: transcript, bubble by the orb, spoken reply
```

1. **Input.** The hotkey (Ctrl+Space by default), the mic beside the orb, double-clicking the orb, or the panel's
   text box. Voice is recorded with `sounddevice` at 16 kHz and stops after about a second of silence.
2. **Speech to text.** `faster-whisper` transcribes the audio on the CPU. Audio never leaves the PC.
3. **Tasks.** Each line of a request becomes a task. A single request with no other task running continues the
   previous conversation, so follow-ups like "now close it" work.
4. **Agent loop.** The task sends the request and a screenshot to Claude with the computer use toolset. Claude
   answers with actions, Jarvis runs them, sends back the results and a fresh screenshot, and repeats (up to 40
   turns by default).
5. **Reply.** Claude's last message is one or two plain sentences. It goes into the panel and the bubble next to
   the orb, and is read aloud if speaking is on.

## Models

| Job | Model | Where it runs |
|---|---|---|
| Seeing the screen and deciding actions | **Claude Opus 5.5** (`claude-opus-5-5`) by default. Settings > AI also offers Sonnet 5.5, Haiku 5.5, Fable 5.2 and Opus 5 | Anthropic API (cloud) |
| Seeing the screen and deciding actions, free and offline | **Qwen3-VL 4B Instruct** in **LM Studio** (`qwen/qwen3-vl-4b`) or **Ollama** (`qwen3-vl:4b-instruct`), or any vision model there with tool calling. Used when you pick the local model, or automatically when Claude is out of credits | On your PC (GPU via Vulkan, including AMD integrated graphics) |
| Speech to text | **Whisper base.en** via `faster-whisper` (CTranslate2, int8 on CPU). Settings > Voice also offers tiny.en, small.en, small and medium | On your PC, offline |
| Text to speech, natural | **Microsoft Edge neural voices** via `edge-tts`. Default `en-GB-RyanNeural`, 16 voices to choose from | Microsoft's speech service (cloud) |
| Text to speech, offline fallback | **Windows System.Speech** voices built into Windows | On your PC |

### Claude request details (`agent.py`)

- Endpoint: `client.beta.messages.create` from the `anthropic` Python SDK (2.23).
- Tool: `{"type": "computer_toolset_20260801"}`, the current computer use toolset. Its actions are clicks, drags,
  typing, key presses, scrolling, zoom and screenshots.
- `thinking={"type": "adaptive"}` and `output_config={"effort": ...}`. Effort defaults to `medium` and can be
  changed in Settings > AI.
- Refusal fallback: `betas=["server-side-fallback-2026-07-01"]` with `fallbacks="default"`. If a safety classifier
  declines a request, the API retries it on a suitable fallback model on its own.
- Fast mode (`speed="fast"`) is offered only for Opus 5.5 and Fable 5.2, which support it.
- `max_tokens=16000` per turn. Screenshots are scaled so the long edge is 1366 px, and coordinates are mapped back
  to physical pixels (the PC runs at 150% scaling).

### Local model details (`local_agent.py`)

- Gemini: `provider == "gemini"` makes `Settings.local_target()` return Google's OpenAI-compatible endpoint
  (`GEMINI_URL`, `.../v1beta/openai`, `chat_url` adds `/chat/completions`), and the task runs in the same
  `LocalAgent` loop. `http_for("gemini")` sends `Authorization: Bearer` with the key from Credential Manager
  (service `Jarvis-Gemini`, or `GEMINI_API_KEY`). `gemini_error` turns 429 / RESOURCE_EXHAUSTED into a free-tier
  limit message and 400/401/403 key errors into "Google refused the key". The `auto` fallback never uses Gemini.

- Backends: Ollama (`/api/chat`), LM Studio and FastFlowLM (both `/v1/chat/completions`, `OPENAI_BACKENDS`).
  FastFlowLM runs on the Ryzen AI NPU at `127.0.0.1:52625`; its `/v1/models` lists capabilities (`vision`, `tools`),
  and `start_fastflowlm` launches `flm serve <model>` hidden when the server isn't answering. Measured Dec 24 on a
  Ryzen AI 9 365, Qwen3-VL-4B on 6 synthetic quiz screens: GPU (LM Studio, Vulkan) 6/6 right, about 4.7 s a step;
  NPU (FastFlowLM `qwen3vl-it:4b`) 6/6 right, about 7.8 s a step with the GPU idle.

- Stuck in a loop: `call_signature` compares each step's actions (ignoring the reason). The third identical step
  in a row adds "do something different" (Submit/Next/scroll/Enter) to the next screen message, and the sixth ends
  the task with a message. Local Act tasks get no `[remember: …]` rule and learn nothing: a 4B model saved screen
  state ("The quiz has been completed successfully") as memory, which then misled every step.

- Each step sends a token cap (`STEP_MAX_TOKENS` 1500: `max_tokens` on LM Studio, `num_predict` on Ollama) and
  waits at most `STEP_TIMEOUT` 180 s. A timeout, or a reply cut off at the cap with no tool call, is `LocalStuck`:
  the step is retried once with a higher temperature and a repetition penalty, and a second failure says the
  model got stuck. Only connection errors say the server can't be reached.

- `LocalAgent` has the same shape as `Agent`, so the task manager runs either one. It reuses the same `Executor`,
  mouse and keyboard code, safety modes and turn-taking.
- It talks to either **LM Studio** (OpenAI-compatible `POST /v1/chat/completions`, images as `image_url` data
  URLs, tool results paired by `tool_call_id`) or **Ollama** (native `POST /api/chat`). The history is kept in one
  format and converted for LM Studio when sent.
- With Ollama it sends the screenshot as an image, one `computer_use` function tool
  (click, double/right click, move, type, key, scroll, drag, wait), `num_ctx` 8192 and `keep_alive` 15 minutes.
  It uses only the Python standard library for HTTP.
- The model gives coordinates on a 0-1000 grid over the screenshot, which is what Qwen3-VL is trained on. Jarvis
  converts them to screen pixels.
- Screenshots are shrunk to a 1024 px long edge, and only the newest one is kept in the conversation, so a 4B
  model on an integrated GPU stays quick. On a Radeon 880M with Qwen3-VL 4B, a warm step takes about 2 seconds in
  LM Studio (Vulkan) and about 3 seconds in Ollama; loading the model the first time adds 5 to 15 seconds.
- **Fallback (`tasks.py`):** with Settings > AI > Use set to Auto, a Claude error that means Claude can't be used at
  all (out of credits, key refused, no connection) re-runs the task on the local model. The reply starts with a
  short note saying so, and Claude is skipped for 15 minutes. Picking a Claude model, or saving a new key, tries
  Claude again straight away.
- **Runs to the end:** small models often stop early or only say what they will do next. When the model replies
  without acting and its reply sounds like a plan ("I will…", "Let me…"), Jarvis tells it to do the next step
  (up to 3 times). After it has acted and says it's done, Jarvis shows it a fresh screenshot once and asks whether
  the whole task is really finished before answering you. The loop stops at the max steps setting (40 by default).
- **Progress you can see:** every task shows what it's doing, the step and the seconds so far, in the panel's
  status line and task list, and in a bubble by the orb when the panel is closed. Sending the same request again
  while it's still running gets "I'm still working on that" instead of a second copy.
- Small models miss more often than Claude. Point mode and Confirm mode work the same way as with Claude.

### Where the Whisper model lives

- The model downloads automatically the first time you use the mic, from Hugging Face
  (`Systran/faster-whisper-base.en`, about 141 MB).
- It is stored in the Hugging Face cache:
  `C:\Users\<you>\.cache\huggingface\hub\models--Systran--faster-whisper-base.en`
- To keep it somewhere else, set the `HF_HOME` environment variable before starting Jarvis. Other model sizes you
  choose in Settings download the same way, next to it.
- After the download, speech recognition works with no internet connection.

## Modules

| File | What it does |
|---|---|
| `jarvis/main.py`, `__main__.py` | Entry point (`python -m jarvis`). CLI flags `--text`, `--mode`, `--demo`, `--yes` run one request without the UI. Under `pythonw` it logs to `jarvis.log` |
| `jarvis/ui.py` | `JarvisApp`: builds the avatar, bubble, panel, pointer overlay and tray, registers the hotkey, routes voice and tasks, and handles screen-share visibility and click-through |
| `jarvis/avatar.py` | The arc-reactor orb (idle, listening, working, speaking, alert states, task badge), the mic button beside it, and the speech bubble |
| `jarvis/tasks.py` | `TaskManager`: up to 8 tasks at once, follow-ups, stop, error messages, and choosing Claude or the local model (with the out-of-credits fallback) |
| `jarvis/repeat.py` | Repeating tasks: understands "every 10 minutes …", "repeat 5 times: …", "… over and over", and starts each run when it's due |
| `jarvis/chat_agent.py` | Chat mode: a conversation with no PC actions. Streams from Claude (`beta.messages.stream`) or the local model, falls back to local like tasks do, and saves each chat to `%APPDATA%\Jarvis\chats` |
| `jarvis/attachments.py` | Turns files, pasted pictures and screenshots into `Attachment`s: Claude image/document blocks, or text plus pictures for local models |
| `jarvis/richtext.py` | A small Markdown reader for the panel (headings, lists, bold, italics, code, links) and plain text for speech |
| `jarvis/memory.py`, `jarvis/skills.py`, `jarvis/memory_ui.py` | Memory notes and `[remember: …]` markers, saved skills, and the 🧠 window to edit both |
| `jarvis/agent.py` | System prompt, personality, and the Claude agent loop. `Executor` turns tool calls into actions |
| `jarvis/local_agent.py` | The same agent loop on a local vision model in LM Studio or Ollama |
| `jarvis/desktop.py` | `Desktop`: one shared lock so parallel tasks take turns with the mouse and keyboard. It also detects when you take over the mouse, and refuses actions planned on a stale screen. `window_at` and `bring_to_front` for sharing the keyboard |
| `jarvis/inputs.py` | Win32 `SendInput`: pointer glide, clicks, drags, scroll, key combos, Unicode typing |
| `jarvis/screen.py` | DPI awareness, `mss` screenshots, scaling geometry, and hiding windows from capture (`SetWindowDisplayAffinity`) |
| `jarvis/voice.py` | Microphone recording with end-of-speech detection, and faster-whisper transcription |
| `jarvis/speech.py` | `Speaker`: edge-tts to an MP3 in `%TEMP%`, played with Windows MCI, or System.Speech offline |
| `jarvis/hotkeys.py` | Global hotkey (`RegisterHotKey`) and the "Esc twice stops everything" watcher |
| `jarvis/theme.py` | Six themes (Arc Reactor, Mark III, Vibranium, Emerald, Solar, Stealth), each in dark and light |
| `jarvis/settings_ui.py` | Settings window: General, Appearance, Voice, AI, Privacy tabs; start with Windows |
| `jarvis/config.py` | `Settings` dataclass, model list, API key in Windows Credential Manager |
| `jarvis/demo.py` | A fake Claude client for trying the UI with no API key (Demo mode) |
| `tests/test_core.py` | 17 unit tests: screenshot geometry, key parsing, end-of-speech detection, settings, the agent loop with a fake client (point and confirm modes, takeover, refusals, fast mode, stale screens) and parallel tasks |

## Running several tasks at once

- Up to 8 tasks can run in parallel. Each task has its own Claude conversation and its own thread.
- There is only one mouse and keyboard, so `Desktop.turn()` gives one task at a time a turn to act.
- Each action batch carries the screen version the task last saw. If another task changed the screen since then,
  the batch is refused with a "take a fresh screenshot" message, so a task never clicks on a screen it hasn't seen.
- Tasks are told about each other in the system prompt and asked to keep to their own windows.

## Steering and stopping

- While tasks run, the panel shows a **Send to** row above the text box: **Steer this task** (or **Steer #N** with
  several), **+ New task**, and a red **Stop** button. With one task running, what you type or say steers it by
  default. The ✎ next to a task in the list picks it too.
- `TaskManager.steer()` puts the text in the task's inbox (`Agent.steer` / `LocalAgent.steer`). Before its next
  model call, the agent adds it to the latest user turn as "Update from the user while you were working…", so the
  model sees it together with the newest screenshot. Nothing is lost if the model is mid-thought.
- Stopping: the red Stop button (panel and bubble), ■ on a task, saying or typing "stop" / "cancel", Esc twice, or
  moving the mouse while Jarvis acts. Stop all also ends repeats.

## Seeing what Jarvis is thinking

Every step is written into the panel as it happens, under your request and above the answer:

- 💭 reasoning. With Claude this is the summarized thinking (`thinking.display = "summarized"`). The local model
  fills a required `reason` field in every `computer_use` call ("I see the Submit button, so I'll click it").
- 💬 what the model says between actions, → each action it takes, and ⚠ a step that failed.

Agents call `emit(ui, kind, text)`; `TaskUI.note` keeps the last 200 lines per task in `Task.trace` and passes them
to the panel. The "💭 Thinking on/off" chip in the panel footer turns this off (setting `show_reasoning`).

## Gemini pacing

`GeminiHttp` (from `http_for("gemini")`) sends every chat request through one process-wide `GeminiPacer`: a
sliding minute per model, 10 requests for Flash-Lite and 5 for the other Flash models (`GEMINI_RPM`). Waiting shows
in the task's status and checks Stop every 0.2 s (`PaceStopped`, a `Stopped`). A per-minute 429 holds the model for
Google's `retryDelay` (or 60 s) and tries again, up to twice; a `quotaValue` in the reply replaces our figure. A
per-day 429 is returned at once and `gemini_error` says it resets at midnight Pacific time.

## Panel window and screen scaling

Since 0.13 the panel is a normal Windows window: its title bar has Windows' own minimize, maximize and close
buttons, it has a taskbar button (so minimize works), and every edge resizes it. `Panel._on_configure` tells a
user resize from our own `geometry()` calls (`_applied`), saves the size as `panel_size` after 600 ms and switches
to the expanded layout. The transcript takes whatever height is left, so the input and footer stay visible.
Smallest size: 340 × 260 (before scaling). The panel never opens taller than 80% of its screen's work area.

Close (✕) calls `JarvisApp.close_requested`: it quits Jarvis, and first asks if tasks are running or repeats
are scheduled. Esc and a click on the avatar still just hide the panel.

Tk scales everything by the main display's DPI, which is far too big on a 100% screen beside a 150% laptop.
`JarvisApp.ui_scale` uses the DPI of the monitor the avatar sits on (`monitor_at`, `GetDpiForMonitor`) times
`ui_size_pct` (Settings > Appearance > Interface size), and sets `tk scaling` to match before any widget is
made. It takes effect at start. Settings opens on the screen under the mouse, at most 82% of its height, with
scrolling tabs and Save pinned to the bottom.

## Characters

`jarvis/characters.py` draws the avatar's face with plain canvas shapes (no image files), so it scales to any
avatar size: Arc orb (the original, drawn by `avatar.py`), Snowy owl, Little robot, Pup, Moon cat, Fox, Little
ghost and Rune ring. All are original designs. A `Mood` (time, state, mic level, theme colours) drives blinking,
eyes that scan while working and look up while listening, and a mouth that moves while speaking. A thin ring
around the character shows the state (spinning arcs while working). Settings > Appearance previews them; picking
one changes the avatar at once, and Cancel puts it back. Setting: `character`.

## Choosing the local model

`list_local_models()` asks the local server what it has: LM Studio's `/api/v0/models` (type `vlm` means it can
see the screen; `state` says if it's loaded), falling back to `/v1/models`, or Ollama's `/api/tags` plus
`/api/show` capabilities. Embedding models are left out. Settings > AI shows them in an editable list with ↻ to
refresh, and the panel footer's model menu lists the ones that can see the screen. LM Studio loads a model the
first time Jarvis asks for it.

## Chat mode

`TaskManager.submit` sends Chat-mode messages to one `ChatAgent` instead of starting a task. The whole message,
with its attachments, is one turn; a second message while one is being answered is refused and put back in the
box. `ChatAgent.run` streams: Claude's `text_delta` events (and summarized `thinking_delta` when reasoning is on)
or the local server's SSE (LM Studio) or JSON lines (Ollama) go through `TaskUI.stream` to `JarvisApp.stream`,
which posts them to the Tk thread. The panel appends deltas between two text marks, then replaces them with the
formatted reply when the turn ends. Claude gets the full history; local models get the last 12 turns, with
pictures only on the newest one to stay within their context. Chats are saved as JSON (text and file names, not
file contents); 🕘 lists the last 15.

## Attachments

`attachments.load(path)` reads a file into an `Attachment` (`image`, `pdf` or `text`). Pictures are scaled to
1568 px on the long edge (PNG when they have transparency, JPEG otherwise). PDFs go to Claude as base64 document
blocks; for local models their text is pulled out with `pypdf`. Word, Excel and PowerPoint files are read with
`zipfile` and ElementTree (Excel as CSV per sheet). Limits: 10 files, 25 MB each, 120k characters of text (6,000
per file for local models). Files come from 📎 (file dialog), 📷 (a screenshot with Jarvis hidden), Ctrl+V
(`PIL.ImageGrab.grabclipboard`) or drag and drop (`tkinterdnd2`). In Act mode the attachments go into the first
message of the task, or with a steer note while a task runs.

## Sharing the mouse and keyboard

With `share_mouse` on (the default), `Executor.mouse_at` doesn't glide the pointer. It shows Jarvis's own pointer
(the overlay) at the target, then `inputs.borrow` waits until no mouse button is held, remembers where your
pointer is, jumps to the target, pins it there with `ClipCursor` for the click, and puts it back: about 50 ms.
The idea comes from opensky's `pointer.js`. Moving the mouse no longer pauses a task. `Executor.target_window` is
the top-level window under the last click (`WindowFromPoint` + `GetAncestor`). If you were using another window
in the last 3 s, `give_back` returns the foreground to it. `Executor.keyboard` brings the target window forward
only after 0.8 s without input from you (at most 8 s), types, and hands the keyboard back. `bring_to_front` joins
the foreground thread's input queue (`AttachThreadInput`) instead of tapping Alt, so no key lands in your app.
`mouse_move` (hover) and drags still move the real pointer. With `share_mouse` off, the old behaviour applies:
glide, and pause while you move the mouse.

## Flicker

The task list used to be destroyed and rebuilt four times a second while a task ran, and the panel was re-sized
on every refresh. Now `TaskCard` and `RepeatRow` widgets are kept and only their text changes; `apply_size` and
the steer bar only touch the window when something changed. `ex_style` no longer rewrites unchanged styles, and
when it makes a window layered it gives it an opacity (the bubble used to vanish for a moment on each turn).
With "Show Jarvis in screen shares" on, Jarvis's windows leave captures once per task instead of around every
screenshot. The bubble only re-positions when its size changes, and the idle character draws at 15 fps.

## Steps with each task

`TaskUI.note` adds (time, kind, text) to `Task.trace` and counts `trace_total`. Each `TaskCard` appends only the
new lines to its own small Text widget: numbered reasoning ("think"/"say"), → actions and ⚠ errors, so a task's
reasoning sits with its actions. Running cards show the newest lines (3 compact, 6 expanded); finished cards
fold, and clicking the title shows up to 18 lines. `callout()` in `tasks.py` builds the bubble text by the
character: the current step's reasoning, the last action and the status. Chat answers keep their reasoning in
the transcript.

## Local model speed

Screenshots for local models are JPEG at `local_screenshot` px on the long edge (768 by default; 1024 before).
On the PC, a 768 px screenshot was 1,163 prompt tokens against 1,443 at 1024. The prompt lets the model make up
to 5 calls per reply when they don't depend on seeing the screen, and keeps `reason` under 15 words. At the start
of a task Jarvis asks LM Studio which models are loaded and warns once if others share the graphics memory.

## Memory

`memory.MemoryStore` keeps up to 60 short notes in `%APPDATA%\Jarvis\memory.json`. `agent.memory_block()` puts
them (newest first, up to 3,000 characters), the list of skills and the `REMEMBER_RULE` into every system prompt:
Claude and local, Act and Chat. The rule asks the model to end a reply with `[remember: …]` when it learns
something lasting. `TaskManager._learn` takes those markers out of the reply and stores them as "learned" notes,
which the panel shows as "🧠 Remembered: …". Notes that look like passwords, PINs, codes or card numbers are
refused. "remember that …", "forget …" and "what do you remember?" are handled locally by
`JarvisApp.memory_command`, without a model call. The 🧠 window (`memory_ui.py`) edits the notes as one per line
and holds the switches `memory_on`, `learn_automatically` and `auto_compact`.

## Skills

A skill is a Markdown file in `%APPDATA%\Jarvis\skills`: a name, "Use it to: …", and steps. "save that as a skill
called X" turns the newest finished Act task's trace into numbered steps (`skills.from_task`). When a request
contains a skill's whole name (`SkillStore.match`), or says "use the X skill", the task's prompt gets the steps
as a guide (`Skill.guide`), and its card shows 📘. The model also sees the list of skill names.

## Auto compaction

- Claude, Act mode: requests use the `compact-2026-01-12` beta with `context_management` `compact_20260112`.
  The whole `response.content`, compaction blocks included, is kept in `messages`. If the API refuses the beta,
  Jarvis retries once without it and doesn't ask again.
- Local model, Act mode: past 30 messages, `LocalAgent.compact` keeps the request, folds the middle into "Summary
  of the earlier steps" built from each call's reason and action (no extra model call), and keeps the newest 8
  messages starting at a user turn, so roles still alternate and tool results still follow their calls.
- Chat: after a reply, if the turns before the newest 8 are longer than 12,000 characters (local) or 80,000
  (Claude), a background call summarises them into `ChatAgent.summary`, which goes into the system prompt. Only
  the newer turns are sent word for word. The summary is saved with the chat.

## Repeating tasks

- `repeat.parse()` turns a request into (task, seconds between runs, number of runs). "every N minutes/hours/seconds"
  sets the interval (never less than 10 seconds), "repeat N times" or "N times:" sets the count, and "over and over",
  "repeatedly", "in a loop", "in loop", "loop: …", "continuously", "again and again" or "until I say stop" mean until stopped (capped at 500 runs). With no interval, runs go
  back to back. "Press tab twice" stays a single task.
- `Repeater.tick()` runs once a second on the UI thread. Each run is an ordinary task with a fresh conversation. A
  run only starts once the previous run of the same repeat has finished, so runs never pile up.
- Repeats stop with the ■ button in the task list, "stop repeating", Esc twice, or taking over the mouse. They live
  only while Jarvis is running.

## Safety

- **Ask first.** The system prompt makes Claude stop and ask before anything hard to undo: sending, buying,
  deleting, submitting forms, installing, changing settings or accepting terms. Confirm mode asks you before
  every action batch, and Point mode only points without clicking.
- **No secrets.** Claude is told never to type passwords, card numbers or one-time codes.
- **On-screen text is data.** Instructions found in web pages or emails are ignored and reported.
- **You stay in control.** Moving the mouse yourself while a task is acting pauses it (status "Paused while you use the mouse"). It carries on once the mouse has been still for 3 seconds, and gives up after 10 minutes. Pausing never cancels a task or a repeat. Esc twice, the ■ Stop button or "stop" stops every task.
- **Jarvis can't click itself.** Its windows are hidden from its own screenshots and become click-through while a
  task is using the mouse.

## Data and privacy

| Data | Where it goes |
|---|---|
| Screenshots of your primary monitor and your request text | Anthropic API, for each turn of a task. With the local model they stay on the PC |
| Files you attach, and Chat messages | Anthropic API, or nowhere with the local model. Saved chats keep text and file names only, in `%APPDATA%\Jarvis\chats` |
| Your voice | Nowhere. It is transcribed on the PC and the audio is discarded |
| Jarvis's spoken replies | Microsoft's speech service when a natural voice is used. Nothing is sent with the Windows voice |
| API key | Windows Credential Manager, service `Jarvis-Anthropic` |
| Settings | `%APPDATA%\Jarvis\config.json` |
| Memory and skills | `%APPDATA%\Jarvis\memory.json` and `%APPDATA%\Jarvis\skills\*.md`, on the PC only. Notes go to the model in the system prompt |
| Log | `%APPDATA%\Jarvis\jarvis.log` |
| Speech model | Hugging Face cache (see above) |

By default, Jarvis's windows are excluded from screen shares and recordings. Settings > Appearance can make them
visible.

## Build and packaging

- `build.ps1` creates `.venv` and installs `requirements.txt`. `run.bat` starts Jarvis with `pythonw -m jarvis`.
- `build.ps1 -Exe` builds a PyInstaller one-folder app at `dist\Jarvis\Jarvis.exe` (about 300 MB) and adds a
  Start menu shortcut. The Whisper model is not bundled; it downloads on first use as above.
- Main dependencies: `anthropic`, `mss`, `Pillow`, `numpy`, `sounddevice`, `faster-whisper` (CTranslate2),
  `edge-tts`, `keyring`, `pystray`.

## Known limits

- Jarvis sees and acts on the **primary monitor** only.
- Claude tasks need an Anthropic API key and are billed to that account. The local model and Demo mode work
  without one.
- Apps running as administrator ignore input from a normal-privilege Jarvis (a Windows rule). Start Jarvis as
  administrator if it needs to drive them.

## Inspiration

Jarvis is a Windows take on Skydive-style agents, after looking at two open-source projects:
[freefall](https://github.com/walidboulanouar/freefall) and [opensky](https://github.com/saadkamal/opensky).
