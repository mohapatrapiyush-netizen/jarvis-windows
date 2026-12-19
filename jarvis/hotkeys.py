"""A global hotkey (RegisterHotKey) and the "Esc twice to stop" watcher."""
from __future__ import annotations

import sys
import threading
import time

from . import inputs

MODS = {"alt": 0x1, "ctrl": 0x2, "control": 0x2, "shift": 0x4, "win": 0x8, "super": 0x8}
MOD_NOREPEAT = 0x4000


def parse_hotkey(spec: str) -> tuple[int, int]:
    parts = [p.strip().lower() for p in spec.split("+") if p.strip()]
    if not parts:
        raise ValueError("empty hotkey")
    mods = 0
    for p in parts[:-1]:
        if p not in MODS:
            raise ValueError(f"unknown modifier {p!r}")
        mods |= MODS[p]
    vk, _ = inputs.vk_for(parts[-1])
    return mods, vk


class HotkeyThread(threading.Thread):
    """Calls `callback` (on this thread) each time the hotkey is pressed."""

    def __init__(self, spec: str, callback):
        super().__init__(daemon=True)
        self.spec = spec
        self.callback = callback
        self.error: str | None = None
        self.ready = threading.Event()
        self._tid = None

    def run(self):
        if sys.platform != "win32":
            self.error = "Hotkeys work on Windows only"
            self.ready.set()
            return
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._tid = kernel32.GetCurrentThreadId()
        mods, vk = parse_hotkey(self.spec)
        if not user32.RegisterHotKey(None, 1, mods | MOD_NOREPEAT, vk):
            self.error = f"{self.spec} is already used by another app. Pick another shortcut in Settings."
            self.ready.set()
            return
        self.ready.set()
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == 0x0312:  # WM_HOTKEY
                    try:
                        self.callback()
                    except Exception:
                        pass
        finally:
            user32.UnregisterHotKey(None, 1)

    def close(self):
        if self._tid and sys.platform == "win32":
            import ctypes

            ctypes.windll.user32.PostThreadMessageW(self._tid, 0x0012, 0, 0)  # WM_QUIT


class EscWatcher(threading.Thread):
    """Sets `stop` when Escape is pressed twice within `window` seconds, ignoring our own key presses."""

    def __init__(self, stop: threading.Event, injecting: threading.Event, window: float = 0.8):
        super().__init__(daemon=True)
        self.stop_event = stop
        self.injecting = injecting
        self.window = window
        self.active = threading.Event()
        self._quit = threading.Event()

    def run(self):
        was_down = False
        last_press = 0.0
        while not self._quit.is_set():
            if not self.active.is_set():
                was_down = False
                time.sleep(0.05)
                continue
            down = inputs.key_state(0x1B)
            if down and not was_down and not self.injecting.is_set():
                now = time.monotonic()
                if now - last_press <= self.window:
                    self.stop_event.set()
                    last_press = 0.0
                else:
                    last_press = now
            was_down = down
            time.sleep(0.02)

    def quit(self):
        self._quit.set()
