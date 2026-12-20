# Installing Jarvis on your PC

Jarvis runs on **Windows 10 or 11 (64-bit)**. You don't need Python.

## 1. Download and unzip

1. Open the repository's **Releases** page and download `Jarvis-<version>-windows-x64.zip`. It is about 120 MB.
2. Right-click the zip, choose **Extract All**, and pick a folder you'll keep, for example
   `C:\Users\<you>\Apps\Jarvis`. Jarvis needs all the files in that folder, so don't move `Jarvis.exe` out of it.
3. Double-click `Jarvis\Jarvis.exe`.

**"Windows protected your PC".** Jarvis isn't code-signed, so SmartScreen may warn you the first time. Click
**More info**, then **Run anyway**. Some antivirus apps are wary of programs that move the mouse and type, which is
what Jarvis does. If yours blocks it, allow `Jarvis.exe` in your antivirus.

## 2. Add your own Anthropic API key

Jarvis uses Claude through the Anthropic API, and each person needs their own key. Usage is billed to that key's
account, separately from any Claude.ai subscription.

1. Sign in at [console.anthropic.com](https://console.anthropic.com), add some credit under **Billing**, and set a
   spend limit.
2. Go to **API Keys**, choose **Create Key** and copy it.
3. In Jarvis, open **Settings > AI** and paste the key. It is stored in Windows Credential Manager, not in a file.

If you just want to look around first, turn on **Demo mode** in Settings > AI. It needs no key.

### No API key? Use a free local model

Jarvis can run on a vision model on your PC instead of Claude. It's free and private, but small models are much
weaker at clicking the right thing, so expect misses on anything beyond simple tasks.

**With LM Studio (usually faster on laptops):**

1. Install LM Studio from [lmstudio.ai](https://lmstudio.ai) and open it once.
2. In a terminal, run `lms get qwen/qwen3-vl-4b` (about 3.2 GB), then `lms server start`. In LM Studio's settings
   you can make it start with Windows so the server is always there.
3. In Jarvis, open **Settings > AI**, set **Local model > Run it with** to **LM Studio**.

**Or with Ollama:** install it from [ollama.com](https://ollama.com), run `ollama pull qwen3-vl:4b-instruct`, and
set **Run it with** to **Ollama**.

Then set **Use** to **Local model only**. The default setting uses Claude and switches to the local model on its
own when Claude is out of credits.

## 3. Use it

- Press **Ctrl+Space**, or click the small **mic** next to the orb, and say what you want. You can also click the
  orb and type.
- While a task runs, type or say what to change ("use Chrome instead") to steer it, or press the red **Stop**
  button. Choose **+ New task** above the box to start something else at the same time.
- To repeat something, just say so: "every 10 minutes, check my inbox" or "repeat 5 times: refresh the page".
  Say "stop repeating" to stop.
- Press **Esc twice** to stop everything. Moving the mouse yourself also stops a task.
- Right-click the orb for the menu. You can drag the orb anywhere.

The first time you use the mic, Jarvis downloads its speech recognition model (about 141 MB) from Hugging Face.
After that, speech recognition works offline.

## 4. Optional

- **Start with Windows**: Settings > General.
- **Visible in screen shares**: Jarvis hides itself from Teams and Zoom shares by default. Settings > Appearance
  turns that off.
- **Voice, theme, model, personality**: see the other Settings tabs.

## Uninstall

Quit Jarvis from its tray icon and delete its folder. To remove everything else, also delete:

- `%APPDATA%\Jarvis` (settings and log)
- `Jarvis-Anthropic` in Windows Credential Manager (your key)
- `%USERPROFILE%\.cache\huggingface\hub\models--Systran--faster-whisper-*` (the speech model)

## Building from source instead

If you have Python 3.11, clone the repository and run `build.ps1` (or `build.ps1 -Exe` to build `Jarvis.exe`). See
the README for details.
