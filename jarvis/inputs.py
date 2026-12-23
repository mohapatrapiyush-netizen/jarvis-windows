"""Mouse and keyboard through the Win32 SendInput API (no third-party input library).

Key names follow the xdotool style the model uses ("Return", "ctrl+s", "super", "Page_Down").
"""
from __future__ import annotations

import sys
import time

VK = {
    "backspace": 0x08, "tab": 0x09, "return": 0x0D, "enter": 0x0D, "kp_enter": 0x0D,
    "shift": 0x10, "shift_l": 0xA0, "shift_r": 0xA1,
    "ctrl": 0x11, "control": 0x11, "control_l": 0xA2, "control_r": 0xA3,
    "alt": 0x12, "alt_l": 0xA4, "alt_r": 0xA5, "menu": 0x5D,
    "pause": 0x13, "caps_lock": 0x14, "capslock": 0x14,
    "escape": 0x1B, "esc": 0x1B, "space": 0x20,
    "page_up": 0x21, "prior": 0x21, "pageup": 0x21, "page_down": 0x22, "next": 0x22, "pagedown": 0x22,
    "end": 0x23, "home": 0x24, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "print": 0x2C, "printscreen": 0x2C, "insert": 0x2D, "delete": 0x2E, "del": 0x2E,
    "super": 0x5B, "super_l": 0x5B, "super_r": 0x5C, "win": 0x5B, "windows": 0x5B,
    "cmd": 0x5B, "command": 0x5B, "meta": 0x5B,
    "num_lock": 0x90, "scroll_lock": 0x91,
    "volumemute": 0xAD, "audiomute": 0xAD, "xf86audiomute": 0xAD,
    "volumedown": 0xAE, "audiolowervolume": 0xAE, "xf86audiolowervolume": 0xAE,
    "volumeup": 0xAF, "audioraisevolume": 0xAF, "xf86audioraisevolume": 0xAF,
    "medianext": 0xB0, "audionext": 0xB0, "mediaprev": 0xB1, "audioprev": 0xB1,
    "mediaplaypause": 0xB3, "audioplay": 0xB3,
    "minus": 0xBD, "plus": 0xBB, "equal": 0xBB, "comma": 0xBC, "period": 0xBE,
    "slash": 0xBF, "backslash": 0xDC, "semicolon": 0xBA, "apostrophe": 0xDE,
    "grave": 0xC0, "bracketleft": 0xDB, "bracketright": 0xDD,
}
for _i in range(1, 25):
    VK[f"f{_i}"] = 0x6F + _i
MODIFIER_VKS = {0x10, 0x11, 0x12, 0x5B, 0x5C, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5}
EXTENDED_VKS = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B, 0x5C, 0x5D, 0xA3, 0xA5, 0x90, 0x2C}


def vk_for(name: str) -> tuple[int, bool]:
    """Return (virtual key, needs_shift) for one key name or a single character."""
    low = name.strip().lower()
    if low in VK:
        return VK[low], False
    if len(name) == 1:
        ch = name
        if ch.isalpha() and ch.isascii():
            return ord(ch.upper()), False
        if ch.isdigit():
            return ord(ch), False
        if sys.platform == "win32":
            import ctypes

            r = ctypes.windll.user32.VkKeyScanW(ord(ch))
            if r != -1:
                return r & 0xFF, bool(r & 0x100)
    raise ValueError(f"Unknown key: {name!r}")


def parse_combo(combo: str) -> list[int]:
    """'ctrl+shift+t' -> [VK_CONTROL, VK_SHIFT, 'T']. A literal '+' key is written 'plus'."""
    parts = [p for p in combo.replace(" ", "").split("+") if p] if combo.strip() != "+" else ["+"]
    if not parts:
        raise ValueError("Empty key combination")
    vks: list[int] = []
    for p in parts:
        vk, shift = vk_for(p)
        if shift and 0x10 not in vks:
            vks.insert(0, 0x10)
        vks.append(vk)
    return vks


def modifiers_from_text(text: str | None) -> list[int]:
    if not text:
        return []
    vks = parse_combo(text)
    bad = [v for v in vks if v not in MODIFIER_VKS]
    if bad:
        raise ValueError(f"Only modifier keys can be held during a click, got {text!r}")
    return vks


# ---------------------------------------------------------------- Win32 plumbing
if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    ULONG_PTR = ctypes.c_size_t

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]

    class _U(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

    class INPUT(ctypes.Structure):
        _anonymous_ = ("u",)
        _fields_ = [("type", wintypes.DWORD), ("u", _U)]

    user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)

    # Marks our own synthetic input so the takeover detector can ignore it.
    JARVIS_TAG = 0x4A525653

    def _send(*inputs):
        arr = (INPUT * len(inputs))(*inputs)
        n = user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))
        if n != len(inputs):
            raise OSError(f"SendInput blocked ({ctypes.get_last_error()}). "
                          "Windows refuses input to apps running as administrator unless Jarvis is too.")

    def _key(vk: int, up: bool = False):
        flags = (0x0002 if up else 0) | (0x0001 if vk in EXTENDED_VKS else 0)
        return INPUT(type=1, ki=KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=JARVIS_TAG))

    def _unicode(ch_code: int, up: bool = False):
        flags = 0x0004 | (0x0002 if up else 0)
        return INPUT(type=1, ki=KEYBDINPUT(wVk=0, wScan=ch_code, dwFlags=flags, time=0, dwExtraInfo=JARVIS_TAG))

    def _mouse(flags: int, data: int = 0):
        return INPUT(type=0, mi=MOUSEINPUT(dx=0, dy=0, mouseData=data & 0xFFFFFFFF, dwFlags=flags,
                                           time=0, dwExtraInfo=JARVIS_TAG))

    class POINT(ctypes.Structure):
        _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

    def cursor_pos() -> tuple[int, int]:
        p = POINT()
        user32.GetCursorPos(ctypes.byref(p))
        return p.x, p.y

    def move_to(x: int, y: int) -> None:
        user32.SetCursorPos(int(x), int(y))

    def key_down(vk: int) -> None:
        _send(_key(vk))

    def key_up(vk: int) -> None:
        _send(_key(vk, up=True))

    def key_state(vk: int) -> bool:
        return bool(user32.GetAsyncKeyState(vk) & 0x8000)

    class RECT(ctypes.Structure):
        _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG), ("right", wintypes.LONG),
                    ("bottom", wintypes.LONG)]

    def clip_cursor(xy: tuple[int, int] | None) -> None:
        """Pin the pointer to one pixel (None lets it go again)."""
        if xy is None:
            user32.ClipCursor(None)
        else:
            x, y = xy
            user32.ClipCursor(ctypes.byref(RECT(int(x), int(y), int(x) + 1, int(y) + 1)))

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

    def idle_ms() -> int:
        """Milliseconds since the person last used the keyboard or mouse (our own input counts too)."""
        info = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
        if not user32.GetLastInputInfo(ctypes.byref(info)):
            return 10 ** 6
        return (ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF
else:  # Lets tests import this module on Linux/macOS.
    _fake_cursor = [0, 0]

    def cursor_pos() -> tuple[int, int]:
        return tuple(_fake_cursor)

    def move_to(x: int, y: int) -> None:
        _fake_cursor[:] = [int(x), int(y)]

    def _send(*inputs):
        raise OSError("Input only works on Windows")

    def key_down(vk: int) -> None:
        raise OSError("Input only works on Windows")

    key_up = key_down

    def key_state(vk: int) -> bool:
        return False

    def clip_cursor(xy) -> None:
        pass

    def idle_ms() -> int:
        return 10 ** 6


BUTTONS = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}


def glide_to(x: int, y: int, duration: float = 0.12) -> None:
    """Move the cursor in a few steps so apps see hover events (and people can follow it)."""
    sx, sy = cursor_pos()
    steps = max(1, int(duration / 0.012))
    for i in range(1, steps + 1):
        t = i / steps
        t = t * t * (3 - 2 * t)
        move_to(round(sx + (x - sx) * t), round(sy + (y - sy) * t))
        time.sleep(duration / steps)
    move_to(x, y)


def click(button: str = "left", count: int = 1, modifiers: list[int] | None = None) -> None:
    down, up = BUTTONS[button]
    mods = modifiers or []
    for m in mods:
        key_down(m)
    try:
        for i in range(count):
            _send(_mouse(down), _mouse(up))
            if i + 1 < count:
                time.sleep(0.05)
    finally:
        for m in reversed(mods):
            key_up(m)


def mouse_button(down: bool, button: str = "left") -> None:
    _send(_mouse(BUTTONS[button][0 if down else 1]))


def scroll(direction: str, amount: int, modifiers: list[int] | None = None) -> None:
    mods = modifiers or []
    for m in mods:
        key_down(m)
    try:
        for _ in range(max(1, min(int(amount), 50))):
            if direction in ("up", "down"):
                _send(_mouse(0x0800, 120 if direction == "up" else -120))
            else:
                _send(_mouse(0x01000, 120 if direction == "right" else -120))
            time.sleep(0.015)
    finally:
        for m in reversed(mods):
            key_up(m)


def press_combo(combo: str, repeat: int = 1) -> None:
    vks = parse_combo(combo)
    for _ in range(max(1, min(int(repeat), 100))):
        pressed = []
        try:
            for vk in vks:
                key_down(vk)
                pressed.append(vk)
                time.sleep(0.01)
        finally:
            for vk in reversed(pressed):
                key_up(vk)
        time.sleep(0.02)


def hold_combo(combo: str, seconds: float, should_stop=lambda: False) -> None:
    vks = parse_combo(combo)
    end = time.monotonic() + min(float(seconds), 300)
    for vk in vks:
        key_down(vk)
    try:
        while time.monotonic() < end and not should_stop():
            time.sleep(0.05)
    finally:
        for vk in reversed(vks):
            key_up(vk)


def type_text(text: str, should_stop=lambda: False) -> None:
    """Type any Unicode text with KEYEVENTF_UNICODE, so keyboard layout doesn't matter."""
    for ch in text.replace("\r\n", "\n"):
        if should_stop():
            raise InterruptedError("Stopped")
        if ch == "\n":
            press_combo("Return")
            continue
        if ch == "\t":
            press_combo("Tab")
            continue
        data = ch.encode("utf-16-le")
        units = [int.from_bytes(data[i:i + 2], "little") for i in range(0, len(data), 2)]
        _send(*[_unicode(u) for u in units], *[_unicode(u, up=True) for u in units])
        time.sleep(0.004)


class Busy(Exception):
    """The person is holding a mouse button, so Jarvis can't borrow the pointer right now."""


def buttons_held() -> bool:
    return any(key_state(vk) for vk in (0x01, 0x02, 0x04))  # left, right, middle


def borrow(x: int, y: int, act, wait: float = 5.0) -> None:
    """Do one mouse action at (x, y) without taking the mouse away from the person.

    Windows has one real pointer and sends a click to wherever it is. So Jarvis borrows it for a few hundredths
    of a second: jump to the target, pin it there (so a hand on the mouse can't move it mid-click), act, then put
    it back where the person left it. It never clicks in the middle of someone's drag.
    """
    end = time.monotonic() + wait
    while buttons_held():
        if time.monotonic() > end:
            raise Busy("You're holding a mouse button.")
        time.sleep(0.05)
    home = cursor_pos()
    move_to(x, y)
    try:
        clip_cursor((x, y))
        time.sleep(0.015)  # apps need a moment to notice what's under the pointer
        if cursor_pos() != (int(x), int(y)):
            move_to(x, y)
        act()
        time.sleep(0.03)
    finally:
        clip_cursor(None)
        move_to(*home)
