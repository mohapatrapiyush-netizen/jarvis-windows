"""The one shared desktop that every Jarvis task acts on.

Several tasks can think in parallel, but only one at a time may use the mouse and keyboard. A task holds the
desktop for one batch of actions. If another task acted since this task last looked, the batch is refused and
the task is told to take a fresh screenshot, so no task ever clicks based on a stale picture.
"""
from __future__ import annotations

import sys
import threading
from contextlib import contextmanager

from . import inputs


def foreground_window() -> int:
    if sys.platform != "win32":
        return 0
    import ctypes

    return ctypes.windll.user32.GetForegroundWindow()


def bring_to_front(hwnd: int) -> None:
    if sys.platform != "win32" or not hwnd:
        return
    import ctypes

    u = ctypes.windll.user32
    if not u.IsWindow(hwnd):
        return
    if u.IsIconic(hwnd):
        u.ShowWindow(hwnd, 9)  # SW_RESTORE
    # Windows only lets the foreground app hand over focus; a no-op Alt press satisfies that rule.
    inputs.key_down(0x12)
    inputs.key_up(0x12)
    u.SetForegroundWindow(hwnd)


class Desktop:
    def __init__(self):
        self.lock = threading.RLock()
        self.version = 0  # bumps whenever any task changes the screen
        self.stop_all = threading.Event()
        self.injecting = threading.Event()
        self.expected_cursor: tuple[int, int] | None = None
        # Set by the UI: is a screen point on one of Jarvis's own windows? / make them click-through or not.
        self.is_ours = lambda x, y: False
        self.set_passthrough = lambda on: None
        self.our_windows: set[int] = set()
        self.active_task: int | None = None

    @contextmanager
    def turn(self, task_id: int):
        with self.lock:
            self.active_task = task_id
            self.set_passthrough(True)
            try:
                yield
            finally:
                self.set_passthrough(False)
                self.active_task = None

    def remember_cursor(self, xy: tuple[int, int]) -> None:
        self.expected_cursor = xy

    def took_over(self) -> bool:
        """True if the person moved the mouse away from where Jarvis left it (ignoring moves onto Jarvis itself)."""
        if self.expected_cursor is None:
            return False
        cx, cy = inputs.cursor_pos()
        ex, ey = self.expected_cursor
        if abs(cx - ex) <= 40 and abs(cy - ey) <= 40:
            return False
        if self.is_ours(cx, cy):
            self.expected_cursor = (cx, cy)
            return False
        return True

    def window_for_task(self) -> int:
        hwnd = foreground_window()
        return 0 if hwnd in self.our_windows else hwnd
