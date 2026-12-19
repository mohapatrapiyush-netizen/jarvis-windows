"""Spoken replies.

natural: Microsoft's neural voices (the ones Edge's Read Aloud uses) through the edge-tts package. They sound
         close to a person but need the internet, and the reply text goes to Microsoft's speech service.
windows: the voices built into Windows (System.Speech). Offline, more robotic.
Falls back to windows if natural fails.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import time
import uuid

NATURAL_VOICES = {
    "en-GB-RyanNeural": "Ryan, British male (the Jarvis voice)",
    "en-GB-ThomasNeural": "Thomas, British male",
    "en-GB-SoniaNeural": "Sonia, British female",
    "en-GB-LibbyNeural": "Libby, British female",
    "en-US-AndrewNeural": "Andrew, American male, warm",
    "en-US-BrianNeural": "Brian, American male, casual",
    "en-US-GuyNeural": "Guy, American male",
    "en-US-ChristopherNeural": "Christopher, American male, deep",
    "en-US-AvaNeural": "Ava, American female, expressive",
    "en-US-EmmaNeural": "Emma, American female, cheerful",
    "en-US-JennyNeural": "Jenny, American female",
    "en-IN-PrabhatNeural": "Prabhat, Indian English male",
    "en-IN-NeerjaNeural": "Neerja, Indian English female",
    "en-AU-WilliamNeural": "William, Australian male",
    "hi-IN-MadhurNeural": "Madhur, Hindi male",
    "hi-IN-SwaraNeural": "Swara, Hindi female",
}

_PS_SPEAK = (
    "Add-Type -AssemblyName System.Speech; "
    "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
    "if ($env:JARVIS_VOICE) { try { $s.SelectVoice($env:JARVIS_VOICE) } catch {} }; "
    "$s.Rate = [int]$env:JARVIS_RATE; $s.Speak([Console]::In.ReadToEnd())"
)
_PS_LIST = ("Add-Type -AssemblyName System.Speech; (New-Object System.Speech.Synthesis.SpeechSynthesizer)"
            ".GetInstalledVoices() | % { $_.VoiceInfo.Name }")
NO_WINDOW = 0x08000000


def windows_voices() -> list[str]:
    if sys.platform != "win32":
        return []
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", _PS_LIST], capture_output=True, text=True,
                             timeout=20, creationflags=NO_WINDOW)
        return [line.strip() for line in out.stdout.splitlines() if line.strip()]
    except Exception:
        return []


def _mci(command: str) -> int:
    import ctypes

    return ctypes.windll.winmm.mciSendStringW(command, None, 0, None)


class Speaker:
    """Speaks one reply at a time; a new reply or stop() cuts off the current one."""

    def __init__(self, settings, on_state=None):
        self.settings = settings
        self.on_state = on_state or (lambda speaking: None)
        self._gen = 0
        self._proc: subprocess.Popen | None = None
        self._alias: str | None = None
        self._lock = threading.Lock()
        self.last_error: str | None = None

    def say(self, text: str, preview: bool = False) -> None:
        text = (text or "").strip()
        if sys.platform != "win32" or not text:
            return
        if not preview and not self.settings.speak_replies:
            return
        self.stop()
        with self._lock:
            self._gen += 1
            gen = self._gen
        threading.Thread(target=self._run, args=(text, gen), daemon=True).start()

    def _run(self, text: str, gen: int) -> None:
        s = self.settings
        self.on_state(True)
        try:
            if s.tts_engine == "natural":
                try:
                    self._natural(text, gen)
                    return
                except Exception as e:  # offline, blocked, package missing
                    self.last_error = f"Natural voice unavailable ({e}); used the Windows voice."
            self._windows(text)
        finally:
            if gen == self._gen:
                self.on_state(False)

    def _natural(self, text: str, gen: int) -> None:
        import asyncio

        import edge_tts

        s = self.settings
        path = os.path.join(tempfile.gettempdir(), f"jarvis_tts_{uuid.uuid4().hex}.mp3")
        comm = edge_tts.Communicate(text, s.tts_voice, rate=f"{s.tts_rate:+d}%", pitch=f"{s.tts_pitch:+d}Hz")
        asyncio.run(comm.save(path))
        try:
            if gen != self._gen:
                return
            alias = f"jv{gen}"
            self._alias = alias
            if _mci(f'open "{path}" type mpegvideo alias {alias}') != 0:
                raise OSError("couldn't open audio")
            _mci(f"play {alias} wait")
            _mci(f"close {alias}")
        finally:
            self._alias = None
            for _ in range(5):
                try:
                    os.remove(path)
                    break
                except OSError:
                    time.sleep(0.2)

    def _windows(self, text: str) -> None:
        s = self.settings
        env = dict(os.environ, JARVIS_RATE=str(round(s.tts_rate / 10)),
                   JARVIS_VOICE=s.tts_voice if s.tts_engine == "windows" else "")
        try:
            self._proc = subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS_SPEAK],
                                          stdin=subprocess.PIPE, env=env, creationflags=NO_WINDOW)
            # Text goes in on stdin, never into the command line.
            self._proc.communicate(text.encode("utf-8"), timeout=180)
        except Exception:
            pass

    def stop(self) -> None:
        with self._lock:
            self._gen += 1
        alias = self._alias
        if alias and sys.platform == "win32":
            _mci(f"stop {alias}")
            _mci(f"close {alias}")
        p = self._proc
        if p and p.poll() is None:
            try:
                p.kill()
            except Exception:
                pass
        self.on_state(False)
