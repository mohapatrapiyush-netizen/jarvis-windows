"""Characters for the floating avatar: who the face on your desktop is.

Every character is drawn with plain Tk canvas shapes (no image files), so it scales with the avatar size and
reacts to what Jarvis is doing: blinking when idle, looking around while working, the mouth moving while
speaking, perking up while listening. "orb" is the original arc-reactor orb, drawn by avatar.py itself.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

# id -> name shown in Settings. The order is the order in the picker.
CHARACTERS = {
    "orb": "Arc orb",
    "owl": "Snowy owl",
    "robot": "Little robot",
    "pup": "Pup",
    "cat": "Moon cat",
    "fox": "Fox",
    "ghost": "Little ghost",
    "ring": "Rune ring",
}


@dataclass
class Mood:
    t: float = 0.0  # seconds since start
    state: str = "idle"  # idle, listening, working, speaking
    level: float = 0.0  # mic level 0..1
    accent: str = "#36c5f0"
    accent2: str = "#a5f3fc"
    base: str = "#0b1220"
    alert: bool = False

    @property
    def blink(self) -> bool:
        return self.state != "speaking" and (self.t % 4.3) < 0.13

    @property
    def look(self) -> tuple[float, float]:
        """Where the eyes point, each -1..1."""
        if self.state == "working":
            return math.sin(self.t * 2.6), -0.2
        if self.state == "listening":
            return 0.0, -0.35
        return 0.25 * math.sin(self.t * 0.7), 0.1 * math.sin(self.t * 0.45)

    @property
    def mouth(self) -> float:
        """How open the mouth is, 0..1."""
        if self.state == "speaking":
            return 0.3 + 0.7 * abs(math.sin(self.t * 9)) * (0.7 + 0.3 * abs(math.sin(self.t * 23)))
        if self.state == "listening":
            return min(1.0, self.level * 6) * 0.4
        return 0.0

    @property
    def bob(self) -> float:
        return math.sin(self.t * 2.0) * (0.035 if self.state == "idle" else 0.02)


class Pen:
    """Draw in units of the character's radius: (0, 0) is the centre, 1 is the edge."""

    def __init__(self, c, cx: float, cy: float, r: float):
        self.c, self.cx, self.cy, self.r = c, cx, cy, r

    def xy(self, x: float, y: float) -> tuple[float, float]:
        return self.cx + x * self.r, self.cy + y * self.r

    def oval(self, x, y, rx, ry=None, **kw):
        ry = rx if ry is None else ry
        x0, y0 = self.xy(x - rx, y - ry)
        x1, y1 = self.xy(x + rx, y + ry)
        kw.setdefault("outline", "")
        return self.c.create_oval(x0, y0, x1, y1, **kw)

    def poly(self, pts, **kw):
        flat = [v for p in pts for v in self.xy(*p)]
        kw.setdefault("outline", "")
        return self.c.create_polygon(flat, **kw)

    def line(self, pts, **kw):
        flat = [v for p in pts for v in self.xy(*p)]
        kw.setdefault("capstyle", "round")
        return self.c.create_line(flat, **kw)

    def arc(self, x, y, rx, ry, start, extent, **kw):
        x0, y0 = self.xy(x - rx, y - ry)
        x1, y1 = self.xy(x + rx, y + ry)
        kw.setdefault("style", "arc")
        return self.c.create_arc(x0, y0, x1, y1, start=start, extent=extent, **kw)

    def w(self, k: float) -> float:
        """A line width that scales with the size."""
        return max(1.0, self.r * k)


def eye(pen: Pen, m: Mood, x: float, y: float, r: float, iris: str | None = None, pupil: str = "#101418",
        white: str = "#ffffff", slit: bool = False) -> None:
    if m.blink:
        pen.arc(x, y - r * 0.2, r, r * 0.7, 200, 140, outline=pupil, width=pen.w(0.05))
        return
    lx, ly = m.look
    pen.oval(x, y, r, fill=white)
    ix, iy = x + lx * r * 0.32, y + ly * r * 0.32
    if iris:
        pen.oval(ix, iy, r * 0.72, fill=iris)
    if slit:
        pen.oval(ix, iy, r * 0.16, r * 0.55, fill=pupil)
    else:
        pen.oval(ix, iy, r * (0.42 if iris else 0.55), fill=pupil)
    pen.oval(ix - r * 0.22, iy - r * 0.26, r * 0.16, fill="#ffffff")


def smile(pen: Pen, m: Mood, x: float, y: float, w: float, color: str, inside: str = "#5a1e2a") -> None:
    o = m.mouth
    if o > 0.05:
        pen.oval(x, y + w * 0.15, w * 0.55, w * (0.12 + 0.45 * o), fill=inside, outline=color,
                 width=pen.w(0.03))
    else:
        pen.arc(x, y - w * 0.25, w * 0.6, w * 0.45, 210, 120, outline=color, width=pen.w(0.045))


# ---------------------------------------------------------------------------------------------- characters
def draw_owl(pen: Pen, m: Mood) -> None:
    b = m.bob
    feather, shade, line = "#f5f7fa", "#d9e0e8", "#aab4c0"
    pen.poly([(-0.78, -0.35 + b), (-0.62, -0.95 + b), (-0.3, -0.62 + b)], fill=feather, outline=line,
             width=pen.w(0.02))
    pen.poly([(0.78, -0.35 + b), (0.62, -0.95 + b), (0.3, -0.62 + b)], fill=feather, outline=line,
             width=pen.w(0.02))
    pen.oval(0, 0.05 + b, 0.86, 0.84, fill=feather, outline=line, width=pen.w(0.025))
    for sx, sy in ((-0.45, 0.5), (-0.2, 0.62), (0.05, 0.55), (0.3, 0.62), (0.52, 0.45), (-0.6, 0.25), (0.62, 0.2)):
        pen.poly([(sx - 0.05, sy + b), (sx + 0.05, sy + b), (sx, sy + 0.07 + b)], fill="#8c97a5")
    pen.oval(-0.33, -0.08 + b, 0.3, fill=shade)
    pen.oval(0.33, -0.08 + b, 0.3, fill=shade)
    eye(pen, m, -0.33, -0.08 + b, 0.24, iris="#f6c343")
    eye(pen, m, 0.33, -0.08 + b, 0.24, iris="#f6c343")
    o = m.mouth
    pen.poly([(-0.1, 0.16 + b), (0.1, 0.16 + b), (0, 0.33 + b)], fill="#f29a38")
    if o > 0.05:
        pen.poly([(-0.08, 0.2 + b + o * 0.1), (0.08, 0.2 + b + o * 0.1), (0, 0.33 + b + o * 0.16)],
                 fill="#d9782a")


def draw_robot(pen: Pen, m: Mood) -> None:
    b = m.bob
    body, edge, screen = "#e3eaf2", "#9fb0c2", "#0d1a2b"
    glow = m.accent if not m.alert else "#ff5a5a"
    on = (m.t * 2) % 2 < 1.4 or m.state == "working"
    pen.line([(0, -0.62 + b), (0, -0.88 + b)], fill=edge, width=pen.w(0.05))
    pen.oval(0, -0.92 + b, 0.1, fill=glow if on else edge)
    pen.oval(-0.86, 0.02 + b, 0.1, 0.18, fill=edge)
    pen.oval(0.86, 0.02 + b, 0.1, 0.18, fill=edge)
    r = 0.22
    pts = [(-0.78 + r, -0.64), (0.78 - r, -0.64), (0.78, -0.64), (0.78, -0.64 + r), (0.78, 0.66 - r), (0.78, 0.66),
           (0.78 - r, 0.66), (-0.78 + r, 0.66), (-0.78, 0.66), (-0.78, 0.66 - r), (-0.78, -0.64 + r), (-0.78, -0.64)]
    pen.poly([(x, y + b) for x, y in pts], fill=body, outline=edge, width=pen.w(0.03), smooth=True)
    r = 0.14
    pts = [(-0.6 + r, -0.44), (0.6 - r, -0.44), (0.6, -0.44), (0.6, -0.44 + r), (0.6, 0.44 - r), (0.6, 0.44),
           (0.6 - r, 0.44), (-0.6 + r, 0.44), (-0.6, 0.44), (-0.6, 0.44 - r), (-0.6, -0.44 + r), (-0.6, -0.44)]
    pen.poly([(x, y + b) for x, y in pts], fill=screen, smooth=True)
    lx, ly = m.look
    for ex in (-0.26, 0.26):
        x, y = ex + lx * 0.07, -0.08 + ly * 0.06 + b
        if m.blink:
            pen.line([(x - 0.12, y), (x + 0.12, y)], fill=glow, width=pen.w(0.05))
        else:
            pen.oval(x, y, 0.13, 0.15, fill=glow)
            pen.oval(x - 0.04, y - 0.05, 0.035, fill="#ffffff")
    o = m.mouth
    if o > 0.05:
        for i in range(5):
            h = 0.03 + o * 0.12 * (0.5 + 0.5 * abs(math.sin(m.t * 11 + i)))
            x = -0.2 + i * 0.1
            pen.line([(x, 0.24 - h + b), (x, 0.24 + h + b)], fill=glow, width=pen.w(0.045))
    else:
        pen.arc(0, 0.12 + b, 0.18, 0.12, 200, 140, outline=glow, width=pen.w(0.04))


def draw_pup(pen: Pen, m: Mood) -> None:
    b = m.bob
    fur, dark, muzzle = "#d79a5e", "#7b4a26", "#fbf2e6"
    perk = -0.12 if m.state == "listening" else 0.0
    pen.oval(-0.78, 0.05 + b + perk, 0.24, 0.5, fill=dark)
    pen.oval(0.78, 0.05 + b + perk, 0.24, 0.5, fill=dark)
    pen.oval(0, 0.02 + b, 0.72, 0.74, fill=fur)
    pen.oval(-0.32, -0.16 + b, 0.2, 0.2, fill="#e9b783")
    pen.oval(0, 0.34 + b, 0.42, 0.33, fill=muzzle)
    eye(pen, m, -0.28, -0.14 + b, 0.13, pupil="#2a1a10", white="#2a1a10")
    eye(pen, m, 0.28, -0.14 + b, 0.13, pupil="#2a1a10", white="#2a1a10")
    pen.oval(-0.3, -0.36 + b, 0.08, 0.04, fill=dark)
    pen.oval(0.3, -0.36 + b, 0.08, 0.04, fill=dark)
    pen.oval(0, 0.18 + b, 0.13, 0.09, fill="#1d1410")
    pen.oval(-0.04, 0.15 + b, 0.035, 0.02, fill="#6a5a52")
    pen.line([(0, 0.27 + b), (0, 0.34 + b)], fill="#1d1410", width=pen.w(0.035))
    o = m.mouth
    if o > 0.05:
        pen.oval(0, 0.44 + b + o * 0.05, 0.11, 0.06 + o * 0.12, fill="#ef6f86")
    pen.arc(-0.09, 0.3 + b, 0.09, 0.08, 200, 140, outline="#1d1410", width=pen.w(0.03))
    pen.arc(0.09, 0.3 + b, 0.09, 0.08, 200, 140, outline="#1d1410", width=pen.w(0.03))


def draw_cat(pen: Pen, m: Mood) -> None:
    b = m.bob
    fur, ear_in, line = "#9aa4b1", "#f3b6c4", "#5d6673"
    perk = -0.08 if m.state == "listening" else 0.0
    for s in (-1, 1):
        pen.poly([(s * 0.72, -0.1 + b), (s * 0.62, -0.92 + b + perk), (s * 0.18, -0.6 + b)], fill=fur)
        pen.poly([(s * 0.6, -0.28 + b), (s * 0.58, -0.74 + b + perk), (s * 0.3, -0.55 + b)], fill=ear_in)
    pen.oval(0, 0.05 + b, 0.78, 0.7, fill=fur)
    pen.line([(-0.12, -0.55 + b), (-0.08, -0.4 + b)], fill=line, width=pen.w(0.03))
    pen.line([(0.12, -0.55 + b), (0.08, -0.4 + b)], fill=line, width=pen.w(0.03))
    eye(pen, m, -0.3, -0.05 + b, 0.17, iris="#8fdc5a", slit=True)
    eye(pen, m, 0.3, -0.05 + b, 0.17, iris="#8fdc5a", slit=True)
    pen.poly([(-0.07, 0.18 + b), (0.07, 0.18 + b), (0, 0.25 + b)], fill="#f08aa0")
    o = m.mouth
    if o > 0.05:
        pen.oval(0, 0.36 + b, 0.1, 0.04 + o * 0.1, fill="#5a1e2a")
    else:
        pen.arc(-0.07, 0.25 + b, 0.07, 0.07, 200, 140, outline=line, width=pen.w(0.03))
        pen.arc(0.07, 0.25 + b, 0.07, 0.07, 200, 140, outline=line, width=pen.w(0.03))
    for s in (-1, 1):
        for dy in (-0.04, 0.06):
            pen.line([(s * 0.22, 0.25 + b), (s * 0.7, 0.2 + dy * 2 + b)], fill="#e8ecf0", width=pen.w(0.015))
    pen.arc(0.42, -0.62 + b, 0.18, 0.18, 300, 120, outline="#f8e7a1", width=pen.w(0.05))  # a little moon


def draw_fox(pen: Pen, m: Mood) -> None:
    b = m.bob
    fur, white, dark = "#ea7a2e", "#fff6ec", "#3a2418"
    for s in (-1, 1):
        pen.poly([(s * 0.78, -0.25 + b), (s * 0.62, -0.95 + b), (s * 0.22, -0.6 + b)], fill=fur)
        pen.poly([(s * 0.7, -0.68 + b), (s * 0.62, -0.95 + b), (s * 0.48, -0.78 + b)], fill=dark)
        pen.poly([(s * 0.6, -0.35 + b), (s * 0.58, -0.72 + b), (s * 0.34, -0.55 + b)], fill="#f7c9a3")
    pen.poly([(-0.85, -0.3 + b), (0.85, -0.3 + b), (0.75, 0.15 + b), (0.3, 0.55 + b), (0, 0.72 + b),
              (-0.3, 0.55 + b), (-0.75, 0.15 + b)], fill=fur, smooth=True)
    pen.poly([(-0.82, 0.0 + b), (-0.2, 0.2 + b), (0, 0.7 + b), (-0.45, 0.45 + b)], fill=white, smooth=True)
    pen.poly([(0.82, 0.0 + b), (0.2, 0.2 + b), (0, 0.7 + b), (0.45, 0.45 + b)], fill=white, smooth=True)
    eye(pen, m, -0.3, -0.08 + b, 0.13, pupil=dark, white=dark)
    eye(pen, m, 0.3, -0.08 + b, 0.13, pupil=dark, white=dark)
    pen.oval(0, 0.5 + b, 0.1, 0.07, fill=dark)
    o = m.mouth
    if o > 0.05:
        pen.oval(0, 0.62 + b, 0.07, 0.02 + o * 0.06, fill="#5a1e2a")


def draw_ghost(pen: Pen, m: Mood) -> None:
    b = m.bob * 2.2
    body, blush = "#f4f7ff", "#f6b3c4"
    wave = m.t * 4
    pts = [(-0.66, 0.1 + b)]
    pts += [(-0.66 + 0.33 * i, 0.72 + b + 0.06 * math.sin(wave + i * 1.6) * (1 if i % 2 else -1)) for i in range(5)]
    pts += [(0.66, 0.1 + b), (0.66, -0.2 + b), (0.45, -0.72 + b), (0, -0.86 + b), (-0.45, -0.72 + b),
            (-0.66, -0.2 + b)]
    pen.poly(pts, fill=body, outline="#c9d3ea", width=pen.w(0.02), smooth=True)
    lx, ly = m.look
    for ex in (-0.24, 0.24):
        x, y = ex + lx * 0.05, -0.18 + ly * 0.05 + b
        if m.blink:
            pen.line([(x - 0.08, y), (x + 0.08, y)], fill="#1b2233", width=pen.w(0.04))
        else:
            pen.oval(x, y, 0.09, 0.13, fill="#1b2233")
            pen.oval(x - 0.03, y - 0.05, 0.03, fill="#ffffff")
    pen.oval(-0.42, 0.02 + b, 0.1, 0.05, fill=blush)
    pen.oval(0.42, 0.02 + b, 0.1, 0.05, fill=blush)
    o = m.mouth
    pen.oval(0, 0.12 + b, 0.06 + o * 0.03, 0.03 + o * 0.11, fill="#1b2233")


def draw_ring(pen: Pen, m: Mood) -> None:
    gold, deep = "#d8a930", "#8a6414"
    core = "#ff5a5a" if m.alert else m.accent
    speed = {"working": 2.4, "listening": 0.9, "speaking": 1.2}.get(m.state, 0.35)
    a = m.t * speed
    pen.oval(0, 0, 0.92, fill="#2a1f0c", outline=gold, width=pen.w(0.07))
    pen.oval(0, 0, 0.7, outline=deep, width=pen.w(0.03))
    for i in range(16):  # runes between the two circles turn slowly
        ang = a + i * math.pi / 8
        x, y = math.cos(ang) * 0.81, math.sin(ang) * 0.81
        tx, ty = -math.sin(ang) * 0.05, math.cos(ang) * 0.05
        if i % 2:
            pen.line([(x - tx, y - ty), (x + tx, y + ty)], fill=gold, width=pen.w(0.04))
        else:
            pen.oval(x, y, 0.035, fill=gold)
    pts = []
    for i in range(8):  # an eight-point star turning the other way
        ang = -a * 0.7 + i * math.pi / 4
        rr = 0.6 if i % 2 == 0 else 0.3
        pts.append((math.cos(ang) * rr, math.sin(ang) * rr))
    pen.poly(pts, outline=gold, fill="", width=pen.w(0.03))
    pulse = 0.2 + 0.05 * math.sin(m.t * 3) + (m.mouth * 0.08) + min(1.0, m.level * 6) * 0.06
    pen.oval(0, 0, pulse * 1.5, fill="#3b2a0e")
    pen.oval(0, 0, pulse, fill=core)
    pen.oval(0, 0, pulse * 0.45, fill="#ffffff")


DRAW = {
    "owl": draw_owl,
    "robot": draw_robot,
    "pup": draw_pup,
    "cat": draw_cat,
    "fox": draw_fox,
    "ghost": draw_ghost,
    "ring": draw_ring,
}


def draw(c, character: str, cx: float, cy: float, r: float, mood: Mood) -> bool:
    """Draw a character on canvas c. False for "orb" (or anything unknown): the caller draws the orb."""
    fn = DRAW.get(character)
    if not fn:
        return False
    fn(Pen(c, cx, cy, r), mood)
    return True
