"""Colour themes. Each theme has a dark and a light palette; 'system' follows Windows' app mode."""
from __future__ import annotations

import sys
from dataclasses import dataclass

# accent, secondary accent (dark mode); light mode uses deeper versions for contrast
THEMES: dict[str, tuple[str, str, str, str]] = {
    #               dark accent, dark accent2, light accent, light accent2
    "Arc Reactor": ("#35d6ff", "#7ff3ff", "#0077b6", "#00a6d6"),
    "Mark III":    ("#ff4d4d", "#ffc145", "#c8102e", "#b7791f"),
    "Vibranium":   ("#a07cff", "#d6c4ff", "#6d3fe0", "#8b5cf6"),
    "Emerald":     ("#2fe39a", "#a6ffd8", "#078a5a", "#10b981"),
    "Solar":       ("#ffb02e", "#ffe08a", "#c26a00", "#e08e0b"),
    "Stealth":     ("#d7dde8", "#ffffff", "#2b3445", "#475569"),
}


@dataclass(frozen=True)
class Palette:
    name: str
    dark: bool
    bg: str        # window background
    surface: str   # cards, inputs
    surface2: str  # hover, chips
    border: str
    fg: str
    muted: str
    accent: str
    accent2: str
    danger: str
    ok: str
    glow: str      # dim accent for rings and halos
    on_accent: str


def blend(a: str, b: str, t: float) -> str:
    """Mix two #rrggbb colours: t=0 gives a, t=1 gives b."""
    ca = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(ca, cb))


def system_is_dark() -> bool:
    if sys.platform != "win32":
        return True
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
    except OSError:
        return True


def palette(theme: str, appearance: str) -> Palette:
    accent_d, accent2_d, accent_l, accent2_l = THEMES.get(theme, THEMES["Arc Reactor"])
    dark = system_is_dark() if appearance == "system" else appearance != "light"
    if dark:
        bg = "#0a0f1a"
        return Palette(theme, True, bg=bg, surface="#111a2b", surface2="#182338", border=blend(bg, accent_d, 0.28),
                       fg="#e6f1ff", muted="#8696b3", accent=accent_d, accent2=accent2_d, danger="#ff5c6c",
                       ok="#36e3a0", glow=blend(bg, accent_d, 0.35), on_accent="#06101c")
    bg = "#f3f6fb"
    return Palette(theme, False, bg=bg, surface="#ffffff", surface2="#e7edf6", border=blend(bg, accent_l, 0.35),
                   fg="#0f1a2c", muted="#5b6b85", accent=accent_l, accent2=accent2_l, danger="#d62839",
                   ok="#0a8f5b", glow=blend(bg, accent_l, 0.3), on_accent="#ffffff")


TITLE_FONT = ("Bahnschrift SemiBold", 12)
HUD_FONT = ("Bahnschrift", 10)
BODY_FONT = ("Segoe UI", 11)
SMALL_FONT = ("Segoe UI", 9)
MONO_FONT = ("Cascadia Mono", 9)
