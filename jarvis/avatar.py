"""The Jarvis avatar: a small animated arc-reactor orb that floats on the desktop.

States: idle (slow spin, breathing core), listening (core follows your voice), working (fast spin),
speaking (core pulses), alert (red flash). Click to open the panel, drag to move, right-click for a menu,
double-click to talk.
"""
from __future__ import annotations

import math
import time
import tkinter as tk

from .characters import DRAW as CHARACTER_DRAW, Mood, draw as draw_character
from .theme import Palette, blend

KEY = "#010203"  # transparent colour


class Avatar:
    def __init__(self, app, root: tk.Tk, p: Palette, size: int, x: int, y: int):
        self.app = app
        self.p = p
        self.size = size
        self.state = "idle"
        self.level = 0.0  # mic level 0..1
        self.badge = 0
        self.flash_until = 0.0
        pad = 14
        self.mic_r = max(13, int(size * 0.2))  # the mic button beside the orb
        self.mic_w = self.mic_r * 2 + 10
        self.w = size + pad * 2 + self.mic_w  # window width: mic button + orb
        self.h = size + pad * 2
        self.pad = pad
        self.listening = False
        win = self.win = tk.Toplevel(root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg=KEY)
        try:
            win.attributes("-transparentcolor", KEY)
        except tk.TclError:
            pass
        self.canvas = tk.Canvas(win, width=self.w, height=self.h, bg=KEY, highlightthickness=0, cursor="hand2")
        self.canvas.pack()
        win.geometry(f"{self.w}x{self.h}+{x}+{y}")
        c = self.canvas
        c.bind("<ButtonPress-1>", self._press)
        c.bind("<B1-Motion>", self._drag)
        c.bind("<ButtonRelease-1>", self._release)
        c.bind("<Double-Button-1>", lambda e: None if self.on_mic(e.x, e.y) else app.on_avatar_double())
        c.bind("<Button-3>", self._menu)
        self._drag_from = None
        self._moved = False
        self._t0 = time.monotonic()
        self._alive = True
        self._tick()

    # ------------------------------------------------------------------ interaction
    def on_mic(self, x: float, y: float) -> bool:
        mx, my = self.mic_center()
        return (x - mx) ** 2 + (y - my) ** 2 <= (self.mic_r + 3) ** 2

    def mic_center(self) -> tuple[float, float]:
        return self.mic_r + 4, self.h - self.pad - self.mic_r

    def _press(self, e):
        self._on_mic = self.on_mic(e.x, e.y)
        self._drag_from = (e.x_root - self.win.winfo_x(), e.y_root - self.win.winfo_y(), e.x_root, e.y_root)
        self._moved = False

    def _drag(self, e):
        if not self._drag_from:
            return
        dx, dy, sx, sy = self._drag_from
        if abs(e.x_root - sx) + abs(e.y_root - sy) > 4:
            self._moved = True
        if self._moved:
            self.win.geometry(f"+{e.x_root - dx}+{e.y_root - dy}")
            self.app.on_avatar_moved()

    def _release(self, _e):
        if self._moved:
            self.app.save_avatar_position(self.win.winfo_x(), self.win.winfo_y())
        elif getattr(self, "_on_mic", False):
            self.app.on_avatar_mic()
        else:
            self.app.on_avatar_click()
        self._drag_from = None

    def _menu(self, e):
        p = self.p
        m = tk.Menu(self.win, tearoff=0, bg=p.surface, fg=p.fg, activebackground=p.accent,
                    activeforeground=p.on_accent, bd=0)
        m.add_command(label="Ask Jarvis", command=self.app.show_panel)
        m.add_command(label="Talk", command=lambda: self.app.show_panel(listen=True))
        m.add_command(label="Stop all tasks", command=self.app.stop_all)
        m.add_command(label="New conversation", command=self.app.new_conversation)
        m.add_separator()
        m.add_command(label="Settings", command=self.app.open_settings)
        m.add_command(label="Quit Jarvis", command=self.app.quit)
        m.tk_popup(e.x_root, e.y_root)

    # ------------------------------------------------------------------ drawing
    def set_state(self, state: str) -> None:
        self.state = state

    def alert(self) -> None:
        self.flash_until = time.monotonic() + 1.2

    def destroy(self):
        self._alive = False
        self.win.destroy()

    def _tick(self):
        if not self._alive:
            return
        try:
            self.draw(time.monotonic() - self._t0)
        except tk.TclError:
            return
        # Full speed while busy; idle breathing looks the same at half the frame rate and costs half the CPU.
        self.win.after(33 if self.state != "idle" or time.monotonic() < self.flash_until else 66, self._tick)

    def draw(self, t: float) -> None:
        p, c = self.p, self.canvas
        c.delete("all")
        cx, cy = self.mic_w + self.h / 2, self.h / 2
        R = self.size / 2
        state = self.state
        alert = time.monotonic() < self.flash_until
        accent = p.danger if alert else p.accent
        accent2 = p.danger if alert else p.accent2
        base = p.bg if p.dark else p.surface
        speed = {"idle": 25, "listening": 60, "working": 220, "speaking": 45}.get(state, 25)

        # soft halo
        halo = 0.18 + (0.12 * math.sin(t * 2.0) if state == "idle" else 0.25)
        c.create_oval(cx - R - 6, cy - R - 6, cx + R + 6, cy + R + 6, outline=blend(base, accent, halo), width=4)
        # body
        c.create_oval(cx - R, cy - R, cx + R, cy + R, fill=base, outline=blend(base, accent, 0.45), width=2)
        character = getattr(self.app.settings, "character", "orb")
        if character != "orb" and character in CHARACTER_DRAW:
            self._draw_character(character, t, cx, cy, R, state, accent, accent2, base, alert, speed)
        else:
            # outer rotating segments
            r1 = R - 6
            a0 = (t * speed) % 360
            ext = 70 if state != "working" else 40 + 30 * (1 + math.sin(t * 6)) / 2
            for k in range(3):
                c.create_arc(cx - r1, cy - r1, cx + r1, cy + r1, start=a0 + k * 120, extent=ext, style="arc",
                             outline=accent, width=3)
            # counter-rotating tick ring
            r2 = R * 0.66
            b0 = (-t * speed * 0.6) % 360
            for k in range(12):
                c.create_arc(cx - r2, cy - r2, cx + r2, cy + r2, start=b0 + k * 30, extent=10, style="arc",
                             outline=blend(base, accent2, 0.7), width=2)
            # core
            if state == "listening":
                pulse = 0.55 + min(1.0, self.level * 8) * 0.45
            elif state == "speaking":
                pulse = 0.6 + 0.25 * abs(math.sin(t * 9)) + 0.1 * abs(math.sin(t * 23))
            elif state == "working":
                pulse = 0.6 + 0.08 * math.sin(t * 8)
            else:
                pulse = 0.55 + 0.06 * math.sin(t * 2.2)
            rc = R * 0.42 * pulse / 0.6
            for frac, mix in ((1.0, 0.22), (0.78, 0.45), (0.55, 0.75), (0.32, 1.0)):
                rr = rc * frac
                col = blend(base, accent2 if frac < 0.6 else accent, mix)
                c.create_oval(cx - rr, cy - rr, cx + rr, cy + rr, fill=col, outline="")
            # listening ring
            if state == "listening":
                rl = R * (0.82 + 0.12 * math.sin(t * 5))
                c.create_oval(cx - rl, cy - rl, cx + rl, cy + rl, outline=accent2, width=1)
        self._draw_mic(t, base)
        # task badge
        if self.badge:
            br = max(9, self.size * 0.13)
            bx, by = cx + R * 0.72, cy - R * 0.72
            c.create_oval(bx - br, by - br, bx + br, by + br, fill=accent, outline=base, width=2)
            c.create_text(bx, by, text=str(self.badge), fill=p.on_accent, font=("Bahnschrift SemiBold", int(br)))

    def _draw_character(self, character, t, cx, cy, R, state, accent, accent2, base, alert, speed) -> None:
        """A character face inside a thin status ring: spinning while working, pulsing while listening."""
        c = self.canvas
        r1 = R - 4
        if state == "working":
            a0 = (t * speed) % 360
            for k in range(3):
                c.create_arc(cx - r1, cy - r1, cx + r1, cy + r1, start=a0 + k * 120, extent=50, style="arc",
                             outline=accent, width=3)
        elif state == "listening":
            rl = r1 * (0.97 + min(1.0, self.level * 8) * 0.05)
            c.create_oval(cx - rl, cy - rl, cx + rl, cy + rl, outline=accent2, width=2)
        elif state == "speaking":
            w = 2 + 2 * abs(math.sin(t * 9))
            c.create_oval(cx - r1, cy - r1, cx + r1, cy + r1, outline=accent, width=w)
        mood = Mood(t=t, state=state, level=self.level, accent=accent, accent2=accent2, base=base, alert=alert)
        draw_character(c, character, cx, cy, R * 0.8, mood)

    def _draw_mic(self, t: float, base: str) -> None:
        p, c = self.p, self.canvas
        mx, my = self.mic_center()
        r = self.mic_r
        on = self.listening
        if on:
            ring = r + 3 + min(6, self.level * 60)
            c.create_oval(mx - ring, my - ring, mx + ring, my + ring, outline=p.danger, width=2)
        c.create_oval(mx - r, my - r, mx + r, my + r, fill=p.danger if on else base,
                      outline=p.danger if on else blend(base, p.accent, 0.6), width=2)
        col = "#ffffff" if on else p.accent
        k = r / 14
        c.create_rectangle(mx - 3 * k, my - 7 * k, mx + 3 * k, my + 2 * k, fill=col, outline=col)
        c.create_oval(mx - 3 * k, my - 9 * k, mx + 3 * k, my - 4 * k, fill=col, outline=col)
        c.create_oval(mx - 3 * k, my - 1 * k, mx + 3 * k, my + 4 * k, fill=col, outline=col)
        c.create_arc(mx - 7 * k, my - 6 * k, mx + 7 * k, my + 6 * k, start=200, extent=140, style="arc",
                     outline=col, width=2)
        c.create_line(mx, my + 6 * k, mx, my + 9 * k, fill=col, width=2)


class Bubble:
    """A small speech bubble beside the avatar: what Jarvis heard, what it's doing, what it answered."""

    def __init__(self, root: tk.Tk, p: Palette, font_scale: float = 1.0):
        self.p = p
        w = self.win = tk.Toplevel(root)
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        w.configure(bg=p.border)
        self.label = tk.Label(w, bg=p.surface, fg=p.fg, font=("Segoe UI", 10), justify="left", anchor="w",
                              wraplength=int(320 * font_scale), padx=12, pady=8)
        self.label.pack(padx=1, pady=(1, 0), fill="x")
        self.label.bind("<Button-1>", lambda _e: self.hide())
        self.stop_btn = tk.Label(w, text="■  Stop", bg=p.danger, fg="#ffffff", font=("Segoe UI Semibold", 10),
                                 cursor="hand2", padx=12, pady=4)
        self._on_stop = None
        self.stop_btn.bind("<Button-1>", lambda _e: self._stop())
        self._job = None
        w.withdraw()

    def _stop(self):
        if self._on_stop:
            self._on_stop()
        self.hide()

    def show(self, text: str, anchor_xy: tuple[int, int], ms: int = 7000, color: str | None = None, on_stop=None):
        # Only change what differs: re-showing an unchanged bubble every second made it flicker.
        fg = color or self.p.fg
        if self.label.cget("text") != text or str(self.label.cget("fg")) != fg:
            self.label.configure(text=text, fg=fg)
        self._on_stop = on_stop
        if bool(on_stop) != getattr(self, "_stop_shown", False):
            self._stop_shown = bool(on_stop)
            if on_stop:
                self.label.pack_configure(pady=(1, 0))
                self.stop_btn.pack(fill="x", padx=1, pady=(0, 1))
            else:
                self.stop_btn.pack_forget()
                self.label.pack_configure(pady=1)
        w = self.win
        w.update_idletasks()
        ax, ay = anchor_xy
        bw, bh = w.winfo_reqwidth(), w.winfo_reqheight()
        geo = f"{bw}x{bh}+{max(0, ax - bw - 8)}+{max(0, ay - bh - 6)}"
        if geo != getattr(self, "_geo", ""):
            self._geo = geo
            w.geometry(geo)
        if not w.winfo_viewable():
            w.deiconify()
            w.attributes("-topmost", True)
        if self._job:
            w.after_cancel(self._job)
        self._job = w.after(ms, self.hide) if ms else None

    def hide(self):
        self.win.withdraw()

    def destroy(self):
        self.win.destroy()
