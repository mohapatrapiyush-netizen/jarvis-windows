"""Screen capture and the mapping between screenshot pixels and real screen pixels.

Windows scales apps on high-DPI screens. We make the process per-monitor DPI aware
before any window exists, so every coordinate here is a physical pixel.
"""
from __future__ import annotations

import base64
import io
import sys
from dataclasses import dataclass

_dpi_done = False


def make_dpi_aware() -> None:
    global _dpi_done
    if _dpi_done or sys.platform != "win32":
        return
    import ctypes

    try:
        # PER_MONITOR_AWARE_V2
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    _dpi_done = True


@dataclass(frozen=True)
class Geometry:
    """Where the captured monitor sits, and how much the screenshot was shrunk."""

    left: int
    top: int
    width: int  # physical pixels
    height: int
    shot_width: int  # pixels in the image the model sees
    shot_height: int

    @classmethod
    def fit(cls, left: int, top: int, width: int, height: int, long_edge: int) -> "Geometry":
        scale = min(1.0, long_edge / max(width, height))
        return cls(left, top, width, height, max(1, round(width * scale)), max(1, round(height * scale)))

    @property
    def sx(self) -> float:
        return self.width / self.shot_width

    @property
    def sy(self) -> float:
        return self.height / self.shot_height

    def to_screen(self, x: float, y: float) -> tuple[int, int]:
        """Screenshot pixel -> physical desktop pixel (clamped to the monitor)."""
        x = min(max(x, 0), self.shot_width - 1)
        y = min(max(y, 0), self.shot_height - 1)
        return (self.left + int(round(x * self.sx)), self.top + int(round(y * self.sy)))

    def to_shot(self, x: int, y: int) -> tuple[int, int]:
        """Physical desktop pixel -> screenshot pixel."""
        return (int(round((x - self.left) / self.sx)), int(round((y - self.top) / self.sy)))


class Screen:
    def __init__(self, long_edge: int = 1366, monitor_index: int = 1):
        make_dpi_aware()
        import mss

        self._mss = mss.mss()
        mon = self._mss.monitors[monitor_index]
        self.monitor = mon
        self.geometry = Geometry.fit(mon["left"], mon["top"], mon["width"], mon["height"], long_edge)
        # Set by the UI when Jarvis is visible to screen capture, to hide it from its own screenshots.
        self.before_grab = None
        self.after_grab = None

    def grab(self, region: tuple[int, int, int, int] | None = None):
        """Full monitor (scaled to the screenshot size), or a region given in screenshot pixels
        captured at full resolution and scaled to fit the screenshot size."""
        from PIL import Image

        g = self.geometry
        if region is None:
            box = {"left": g.left, "top": g.top, "width": g.width, "height": g.height}
            target = (g.shot_width, g.shot_height)
        else:
            x0, y0, x1, y1 = region
            x0, x1 = sorted((x0, x1))
            y0, y1 = sorted((y0, y1))
            (px0, py0), (px1, py1) = g.to_screen(x0, y0), g.to_screen(x1, y1)
            w, h = max(8, px1 - px0), max(8, py1 - py0)
            box = {"left": px0, "top": py0, "width": w, "height": h}
            scale = min(g.shot_width / w, g.shot_height / h)
            target = (max(1, round(w * scale)), max(1, round(h * scale)))
        if self.before_grab:
            self.before_grab()
        try:
            raw = self._mss.grab(box)
        finally:
            if self.after_grab:
                self.after_grab()
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        if img.size != target:
            img = img.resize(target, Image.LANCZOS)
        return img


def image_block(img) -> dict:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return {
        "type": "image",
        "source": {"type": "base64", "media_type": "image/png", "data": base64.b64encode(buf.getvalue()).decode()},
    }


def exclude_from_capture(hwnd: int, exclude: bool = True) -> bool:
    """Hide (or show) one of our windows in screenshots, screen shares and recordings (Windows 10 2004+)."""
    if sys.platform != "win32" or not hwnd:
        return False
    import ctypes

    WDA_NONE, WDA_EXCLUDEFROMCAPTURE = 0x0, 0x11
    return bool(ctypes.windll.user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE if exclude else WDA_NONE))
