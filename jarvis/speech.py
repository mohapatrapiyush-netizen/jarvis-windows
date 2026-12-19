"""Read replies aloud with the voice built into Windows (System.Speech), no extra packages."""
from __future__ import annotations

import subprocess
import sys
import threading

_SCRIPT = ("Add-Type -AssemblyName System.Speech; "
           "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
           "$s.Rate = 1; $s.Speak([Console]::In.ReadToEnd())")


class Speaker:
    def __init__(self):
        self._proc: subprocess.Popen | None = None

    def say(self, text: str) -> None:
        if sys.platform != "win32" or not text.strip():
            return
        self.stop()

        def run():
            try:
                self._proc = subprocess.Popen(
                    ["powershell", "-NoProfile", "-NonInteractive", "-Command", _SCRIPT],
                    stdin=subprocess.PIPE, creationflags=0x08000000)  # CREATE_NO_WINDOW
                # Text goes in on stdin, never into the command line.
                self._proc.communicate(text.encode("utf-8"), timeout=120)
            except Exception:
                pass

        threading.Thread(target=run, daemon=True).start()

    def stop(self) -> None:
        p = self._proc
        if p and p.poll() is None:
            try:
                p.kill()
            except Exception:
                pass
