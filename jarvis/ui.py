"""The app: avatar, panel, pointer overlay, tray, hotkey, voice and the task manager wired together."""
from __future__ import annotations

import queue
import sys
import threading
import time
import tkinter as tk

from . import APP_NAME
from .avatar import Avatar, Bubble
from .repeat import Repeater, is_stop_command, parse_request, split_requests
from .config import LOCAL_BACKENDS, MODELS, Settings, get_api_key
from .desktop import Desktop, bring_to_front, foreground_window
from .hotkeys import EscWatcher, HotkeyThread
from .screen import Screen, exclude_from_capture
from .settings_ui import SettingsWindow, set_start_with_windows
from .speech import Speaker
from .tasks import STOP_WORDS, Task, TaskManager, callout, last_step
from .theme import BODY_FONT, HUD_FONT, SMALL_FONT, Palette, blend, palette
from .voice import Voice, VoiceUnavailable

KEY = "#010203"
GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WS_EX_APPWINDOW = 0x00040000
PLACEHOLDER = "Ask Jarvis…   (Shift+Enter for a new line, a line of --- between requests runs them in parallel)"
SHORT_MODEL = {"claude-opus-5-5": "Opus 5.5", "claude-sonnet-5-5": "Sonnet 5.5", "claude-haiku-5-5": "Haiku 5.5",
               "claude-fable-5-2": "Fable 5.2", "claude-opus-5": "Opus 5"}


# ---------------------------------------------------------------------- Win32 helpers
def hwnd_of(win: tk.Misc) -> int:
    if sys.platform != "win32":
        return 0
    import ctypes

    win.update_idletasks()
    return ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()


def virtual_screen() -> tuple[int, int, int, int]:
    """Left, top, width and height of the whole desktop across all monitors."""
    if sys.platform != "win32":
        return 0, 0, 1920, 1080
    import ctypes

    m = ctypes.windll.user32.GetSystemMetrics
    return m(76), m(77), m(78), m(79)


def monitor_at(x: int, y: int) -> tuple[tuple[int, int, int, int], float]:
    """The work area (x, y, width, height, taskbar left out) and scale (1.0 = 100%) of the monitor nearest a
    point, in physical pixels."""
    if sys.platform != "win32":
        return (0, 0, 1920, 1040), 1.0
    import ctypes
    from ctypes import wintypes

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

    try:
        u = ctypes.windll.user32
        u.MonitorFromPoint.restype = ctypes.c_void_p  # a handle: the default int return type mangles it
        mon = ctypes.c_void_p(u.MonitorFromPoint(wintypes.POINT(int(x), int(y)), 2))  # nearest
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        u.GetMonitorInfoW(mon, ctypes.byref(mi))
        r = mi.rcWork
        dx, dy = ctypes.c_uint(96), ctypes.c_uint(96)
        try:
            ctypes.windll.shcore.GetDpiForMonitor(mon, 0, ctypes.byref(dx), ctypes.byref(dy))
        except Exception:
            pass
        return (r.left, r.top, r.right - r.left, r.bottom - r.top), dx.value / 96
    except Exception:
        return (0, 0, 1920, 1040), 1.0


def ex_style(hwnd: int, add: int = 0, remove: int = 0) -> None:
    if sys.platform != "win32" or not hwnd:
        return
    import ctypes

    u = ctypes.windll.user32
    get = getattr(u, "GetWindowLongPtrW", u.GetWindowLongW)
    put = getattr(u, "SetWindowLongPtrW", u.SetWindowLongW)
    old = get(hwnd, GWL_EXSTYLE)
    new = (old | add) & ~remove
    if new == old:
        return  # rewriting an unchanged style still makes Windows repaint the window
    put(hwnd, GWL_EXSTYLE, new)
    if new & WS_EX_LAYERED and not old & WS_EX_LAYERED:
        # A window that just became layered stays invisible until it's given an opacity. Without this the
        # bubble blinked out each time Jarvis took a turn with the mouse.
        u.SetLayeredWindowAttributes(hwnd, 0, 255, 0x2)  # LWA_ALPHA, fully opaque


def window_rect(hwnd: int):
    import ctypes
    from ctypes import wintypes

    r = wintypes.RECT()
    ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def is_visible(hwnd: int) -> bool:
    import ctypes

    return bool(ctypes.windll.user32.IsWindowVisible(hwnd))


def dwm_chrome(hwnd: int, dark: bool) -> None:
    """Rounded corners on Windows 11 and a dark or light title bar."""
    if sys.platform != "win32" or not hwnd:
        return
    import ctypes

    dwm = ctypes.windll.dwmapi
    pref = ctypes.c_int(2)  # DWMWCP_ROUND
    dwm.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
    val = ctypes.c_int(1 if dark else 0)
    dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val), ctypes.sizeof(val))


class Overlay:
    """A click-through layer that shows where Jarvis is about to act."""

    def __init__(self, app, geometry):
        self.app = app
        self.g = geometry
        self.win = tk.Toplevel(app.root)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.geometry(f"{geometry.width}x{geometry.height}+{geometry.left}+{geometry.top}")
        self.win.configure(bg=KEY)
        try:
            self.win.attributes("-transparentcolor", KEY)
        except tk.TclError:
            pass
        self.canvas = tk.Canvas(self.win, bg=KEY, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.hwnd = hwnd_of(self.win)
        ex_style(self.hwnd, add=WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
        self._job = None
        self.win.withdraw()

    def point(self, x: int, y: int, label: str, hold_ms: int = 1300):
        p = self.app.p
        x -= self.g.left
        y -= self.g.top
        c = self.canvas
        c.delete("all")
        for r, w, col in ((30, 2, blend(KEY, p.accent, 0.5)), (20, 4, p.accent)):
            c.create_oval(x - r, y - r, x + r, y + r, outline=col, width=w)
        c.create_oval(x - 5, y - 5, x + 5, y + 5, fill=p.accent2, outline="")
        if label:
            t = c.create_text(x + 44, y - 18, text=label, fill=p.on_accent, anchor="w", font=("Bahnschrift", 11))
            x0, y0, x1, y1 = c.bbox(t)
            bg = c.create_rectangle(x0 - 10, y0 - 5, x1 + 10, y1 + 5, fill=p.accent, outline="")
            c.tag_lower(bg, t)
        self.win.deiconify()
        self.win.attributes("-topmost", True)
        if self._job:
            self.win.after_cancel(self._job)
        self._job = self.win.after(hold_ms, self.clear)

    def clear(self):
        self.canvas.delete("all")
        self.win.withdraw()



class RepeatRow:
    """One repeating task in the task list."""

    def __init__(self, panel: "Panel", r):
        p = panel.p
        self.panel = panel
        self.frame = tk.Frame(panel.tasks_frame, bg=p.surface)
        self.frame.pack(fill="x", pady=2)
        tk.Label(self.frame, text="↻", bg=p.surface, fg=p.accent2, font=("Segoe UI Symbol", 11), width=2).pack(
            side="left", padx=(6, 0))
        info = tk.Frame(self.frame, bg=p.surface)
        info.pack(side="left", fill="x", expand=True, pady=3)
        title = r.text if len(r.text) <= 48 else r.text[:47] + "…"
        tk.Label(info, text=title, bg=p.surface, fg=p.fg, font=("Segoe UI", 10), anchor="w").pack(fill="x")
        self.sub = tk.Label(info, text="", bg=p.surface, fg=p.muted, font=SMALL_FONT, anchor="w")
        self.sub.pack(fill="x")
        x = tk.Label(self.frame, text="■", bg=p.surface, fg=p.muted, font=("Segoe UI Symbol", 10), cursor="hand2",
                     padx=8)
        x.pack(side="right")
        x.bind("<Button-1>", lambda _e, i=r.id: (panel.app.repeater.stop(i), panel.app.refresh()))

    def update(self, r):
        text = r.status(self.panel.app.repeater.running(r))[:90]
        if self.sub.cget("text") != text:
            self.sub.configure(text=text)


class TaskCard:
    """One task: its title, what it's doing now, and its steps (what it thought, then what it did), together."""

    def __init__(self, panel: "Panel", task: Task):
        p = self.p = panel.p
        self.panel = panel
        self.full = False
        self.seen = 0  # how many trace lines are already shown
        f = self.frame = tk.Frame(panel.tasks_frame, bg=p.surface)
        top = tk.Frame(f, bg=p.surface)
        top.pack(fill="x")
        self.icon = tk.Label(top, text="", bg=p.surface, fg=p.accent, font=("Segoe UI Symbol", 11), width=2)
        self.icon.pack(side="left", padx=(6, 0))
        info = tk.Frame(top, bg=p.surface)
        info.pack(side="left", fill="x", expand=True, pady=3)
        badge = f"  📘 {task.skill}" if getattr(task, "skill", "") else ""
        self.title = tk.Label(info, text=f"#{task.id}  {task.title}{badge}", bg=p.surface, fg=p.fg, font=("Segoe UI", 10),
                              anchor="w", cursor="hand2")
        self.title.pack(fill="x")
        self.sub = tk.Label(info, text="", bg=p.surface, fg=p.muted, font=SMALL_FONT, anchor="w")
        self.sub.pack(fill="x")
        self.stop = tk.Label(top, text="■", bg=p.surface, fg=p.danger, font=("Segoe UI Symbol", 10), cursor="hand2",
                             padx=8)
        self.stop.bind("<Button-1>", lambda _e, i=task.id: panel.app.tasks.stop(i))
        self.steer = tk.Label(top, text="✎", bg=p.surface, fg=p.accent, font=("Segoe UI Symbol", 10),
                              cursor="hand2", padx=4)
        self.steer.bind("<Button-1>", lambda _e, i=task.id: (panel.set_target(i), panel.entry.focus_set()))
        self.buttons = False
        self.steps = tk.Text(f, bg=p.surface, fg=p.muted, relief="flat", wrap="word", font=SMALL_FONT, height=3,
                             width=1, padx=4, pady=0, cursor="arrow", highlightthickness=0, borderwidth=0)
        self.steps.tag_configure("think", foreground=p.fg, font=("Segoe UI", 9, "italic"), lmargin1=26,
                                 lmargin2=44, spacing1=3)
        self.steps.tag_configure("act", foreground=p.accent2, lmargin1=44, lmargin2=56)
        self.steps.tag_configure("error", foreground=p.danger, lmargin1=44, lmargin2=56)
        self.steps.configure(state="disabled")
        self.more = tk.Label(f, text="", bg=p.surface, fg=p.accent, font=SMALL_FONT, cursor="hand2", anchor="w")
        self.more.bind("<Button-1>", lambda _e: self.toggle())
        self.title.bind("<Button-1>", lambda _e: self.toggle())
        self.step_no = 0
        self.lines = 0
        self._shape = None

    def toggle(self):
        self.full = not self.full
        self._shape = None
        self.panel.app.refresh()

    def _add(self, kind: str, text: str):
        t = self.steps
        t.configure(state="normal")
        nl = "\n" if self.lines else ""  # no blank line left at the bottom
        if kind in ("think", "say"):
            self.step_no += 1
            t.insert("end", f"{nl}{self.step_no}. {text}", "think")
        elif kind == "error":
            t.insert("end", f"{nl}⚠ {text}", "error")
        else:
            t.insert("end", f"{nl}→ {text}", "act")
        self.lines += 1
        t.configure(state="disabled")

    def _fit(self, cap: int):
        """Make the steps box as tall as its wrapped lines, up to cap, showing the newest."""
        t = self.steps
        t.update_idletasks()
        try:
            shown = int((t.count("1.0", "end-1c", "displaylines") or (0,))[0]) + 1
        except (tk.TclError, TypeError, ValueError):
            shown = self.lines
        height = max(1, min(shown, cap))
        if int(t.cget("height")) != height:
            t.configure(height=height)
        t.see("end")
        return shown > cap

    def update(self, task: Task, spin: str, show_steps: bool, expanded: bool):
        p = self.p
        icon, col = {"running": (spin, p.accent), "done": ("✓", p.ok), "failed": ("!", p.danger),
                     "stopped": ("■", p.muted)}[task.status]
        if self.icon.cget("text") != icon:
            self.icon.configure(text=icon, fg=col)
        running = task.status == "running"
        sub = task.progress if running else (task.reply.replace("\n", " ")[:80] if task.reply else task.status)
        sub = sub[:90]
        if self.sub.cget("text") != sub:
            self.sub.configure(text=sub)
        if running != self.buttons:
            self.buttons = running
            if running:
                self.stop.pack(side="right")
                self.steer.pack(side="right")
            else:
                self.stop.pack_forget()
                self.steer.pack_forget()
        total = getattr(task, "trace_total", len(task.trace))
        new = total - self.seen
        if new > 0:
            for _at, kind, text in task.trace[-min(new, len(task.trace)):]:
                self._add(kind, text)
            self.seen = total
        # Running tasks show their latest steps; finished ones fold them away until you click.
        visible = show_steps and self.lines > 0 and (running or self.full)
        cap = 18 if self.full else (6 if expanded else 3)
        shape = (visible, cap, self.full, running)
        changed = shape != self._shape
        if changed:
            self._shape = shape
            self.steps.pack_forget()
            self.more.pack_forget()
            if visible:
                self.steps.pack(fill="x", padx=(0, 6), pady=(0, 2))
            self._more_text = None
        refit = visible and (new > 0 or changed)
        clipped = self._fit(cap) if refit else getattr(self, "_clipped", False)
        if refit:
            self._clipped = clipped
        more = ""
        if show_steps and self.lines:
            if self.full:
                more = "▴ Fewer steps"
            elif not running:
                more = f"▾ Show the {self.step_no or self.lines} steps"
            elif clipped:
                more = "▾ All steps"
        if more != getattr(self, "_more_text", None):
            self._more_text = more
            if more:
                self.more.configure(text=more)
                self.more.pack(fill="x", padx=(32, 0), pady=(0, 3))
            else:
                self.more.pack_forget()


class Panel:
    """The chat panel: header, transcript, task list, confirm card, input and footer."""

    def __init__(self, app):
        self.app = app
        p = self.p = app.p
        s = app.settings
        self.expanded = s.panel_expanded
        w = self.win = tk.Toplevel(app.root)
        # A normal window frame: Windows' own minimize, maximize and close buttons, and drag-to-resize on every edge.
        w.title(APP_NAME)
        w.resizable(True, True)
        w.minsize(app.px(self.MIN_W_ANY), app.px(self.MIN_H_ANY))
        w.protocol("WM_DELETE_WINDOW", app.close_requested)
        w.attributes("-topmost", True)
        w.attributes("-alpha", s.opacity)
        w.configure(bg=p.bg, highlightthickness=1, highlightbackground=p.border)

        # header
        h = self.header = tk.Frame(w, bg=p.bg)
        h.pack(fill="x", padx=14, pady=(12, 6))
        logo = tk.Canvas(h, width=app.px(26), height=app.px(26), bg=p.bg, highlightthickness=0)
        logo.pack(side="left")
        logo.create_oval(2, 2, 24, 24, outline=p.accent, width=2)
        logo.create_oval(9, 9, 17, 17, fill=p.accent2, outline="")
        logo.scale("all", 0, 0, app.dpi, app.dpi)
        titles = tk.Frame(h, bg=p.bg)
        titles.pack(side="left", padx=(10, 0))
        tk.Label(titles, text="J.A.R.V.I.S.", bg=p.bg, fg=p.accent, font=("Bahnschrift SemiBold", 13)).pack(anchor="w")
        self.status = tk.StringVar(value="Online")
        tk.Label(titles, textvariable=self.status, bg=p.bg, fg=p.muted, font=HUD_FONT).pack(anchor="w")
        btns = tk.Frame(h, bg=p.bg)
        btns.pack(side="right")
        self.expand_btn = self._icon(btns, "⤡" if self.expanded else "⤢", self.toggle_expand, "Expand")
        self.history_btn = self._icon(btns, "🕘", lambda: app.history_menu(self.history_btn))
        self._icon(btns, "🧠", app.open_memory)
        self._icon(btns, "⚙", app.open_settings)
        btns.winfo_children()[0].pack_configure()
        tk.Frame(w, bg=p.border, height=1).pack(fill="x", padx=14)

        # transcript
        body = tk.Frame(w, bg=p.bg)
        body.pack(fill="both", expand=True, padx=14, pady=(8, 0))
        self.text = tk.Text(body, bg=p.bg, fg=p.fg, relief="flat", wrap="word", font=BODY_FONT, height=6,
                            padx=2, pady=2, cursor="arrow", highlightthickness=0, borderwidth=0,
                            selectbackground=p.accent, selectforeground=p.on_accent)
        self.text.pack(fill="both", expand=True)
        self.text.tag_configure("you_l", foreground=p.muted, font=("Bahnschrift", 9), spacing1=8)
        self.text.tag_configure("you", foreground=p.fg)
        self.text.tag_configure("j_l", foreground=p.accent, font=("Bahnschrift", 9), spacing1=8)
        self.text.tag_configure("j", foreground=p.fg)
        self.text.tag_configure("err", foreground=p.danger)
        self.text.tag_configure("sys", foreground=p.muted, font=SMALL_FONT, spacing1=6)
        mono = ("Cascadia Mono", 10)
        code_bg = blend(p.bg, p.fg, 0.08)
        self.text.tag_configure("b", font=("Segoe UI Semibold", 11))
        self.text.tag_configure("i", font=("Segoe UI", 11, "italic"))
        self.text.tag_configure("h", font=("Segoe UI Semibold", 13), foreground=p.accent, spacing1=6, spacing3=2)
        self.text.tag_configure("code", font=mono, background=code_bg, foreground=p.accent2)
        self.text.tag_configure("codeblock", font=mono, background=code_bg, lmargin1=10, lmargin2=10, rmargin=10)
        for depth in range(4):
            self.text.tag_configure(f"bullet{depth}", lmargin1=6 + depth * 18, lmargin2=20 + depth * 18)
        self.text.tag_configure("muted", foreground=p.muted)
        self.text.tag_configure("link", foreground=p.accent, underline=True)
        self.text.tag_bind("link", "<Enter>", lambda _e: self.text.configure(cursor="hand2"))
        self.text.tag_bind("link", "<Leave>", lambda _e: self.text.configure(cursor="arrow"))
        self.text.tag_bind("link", "<Button-1>", self._open_link)
        self.text.tag_configure("files", foreground=p.muted, font=SMALL_FONT)
        self.text.tag_configure("copy", foreground=p.muted, font=SMALL_FONT)
        self.text.tag_configure("stream", foreground=p.fg)
        self.text.bind("<Control-c>", lambda _e: self._copy_selection())
        self.text.bind("<Button-3>", self._transcript_menu)
        self._copy_n = 0
        self.text.tag_configure("think", foreground=p.muted, font=("Segoe UI", 9, "italic"), lmargin1=6,
                                lmargin2=22, spacing1=3)
        self.text.tag_configure("act", foreground=p.accent2, font=SMALL_FONT, lmargin1=6, lmargin2=22, spacing1=1)
        self.text.tag_configure("note_err", foreground=p.danger, font=SMALL_FONT, lmargin1=6, lmargin2=22,
                                spacing1=1)
        self.text.configure(state="disabled")

        # tasks
        self.tasks_frame = tk.Frame(w, bg=p.bg)
        self.tasks_frame.pack(fill="x", padx=14)
        # confirm card
        self.confirm = tk.Frame(w, bg=p.surface, highlightthickness=1, highlightbackground=p.accent)
        self.confirm_text = tk.Label(self.confirm, bg=p.surface, fg=p.fg, font=BODY_FONT, wraplength=420,
                                     justify="left", anchor="w")
        self.confirm_text.pack(fill="x", padx=12, pady=(10, 6))
        row = tk.Frame(self.confirm, bg=p.surface)
        row.pack(fill="x", padx=12, pady=(0, 10))
        self._button(row, "Allow  ⏎", lambda: app.answer_confirm(True), primary=True).pack(side="left")
        self._button(row, "Don't", lambda: app.answer_confirm(False)).pack(side="left", padx=8)

        # steer bar: while tasks run, choose where what you type goes, and stop
        self.target: int | None = None  # task id to steer, or None for a new task
        self._target_auto = True  # follow the running task until the person picks
        self.steer_bar = tk.Frame(w, bg=p.bg)

        # attachments waiting to go with the next message
        self.pending: list = []
        self.attach_bar = tk.Frame(w, bg=p.bg)

        # input
        box = self.input_box = tk.Frame(w, bg=p.surface, highlightthickness=1, highlightbackground=p.border)
        box.pack(fill="x", padx=14, pady=(10, 8))
        self.mic = tk.Canvas(box, width=app.px(34), height=app.px(34), bg=p.surface, highlightthickness=0,
                             cursor="hand2")
        self.mic.pack(side="left", padx=(8, 2), pady=6)
        self.mic.bind("<Button-1>", lambda _e: app.toggle_listen())
        self.draw_mic(False)
        self.entry = tk.Text(box, height=1, bg=p.surface, fg=p.fg, insertbackground=p.accent, relief="flat",
                             font=BODY_FONT, wrap="word", highlightthickness=0, borderwidth=0, padx=6, pady=8)
        send = tk.Label(box, text="➤", bg=p.surface, fg=p.accent, font=("Segoe UI Symbol", 14), cursor="hand2")
        send.pack(side="right", padx=10)
        send.bind("<Button-1>", lambda _e: self._enter(None))
        for glyph, tip, cmd in (("📷", "Attach a picture of my screen", self.attach_screen),
                                ("📎", "Attach files or pictures", self.attach_files)):
            b = tk.Label(box, text=glyph, bg=p.surface, fg=p.muted, font=("Segoe UI Emoji", 12), cursor="hand2")
            b.pack(side="right", padx=(0, 2))
            b.bind("<Button-1>", lambda _e, c=cmd: c())
            b.bind("<Enter>", lambda _e, x=b: x.configure(fg=p.accent))
            b.bind("<Leave>", lambda _e, x=b: x.configure(fg=p.muted))
        self.entry.pack(side="left", fill="both", expand=True)
        self.entry.bind("<Return>", self._enter)
        self.entry.bind("<Shift-Return>", lambda _e: None)
        self.entry.bind("<KeyRelease>", lambda _e: self._autosize())
        self.entry.bind("<Key>", self._key, add="+")
        self.entry.bind("<Control-v>", self._paste)
        self.entry.bind("<Control-V>", self._paste)
        self.entry.bind("<Escape>", lambda _e: app.minimize())
        self.entry.bind("<FocusIn>", lambda _e: self._placeholder(False))
        self.entry.bind("<FocusOut>", lambda _e: self._placeholder(True))
        self._ph = False
        self._placeholder(True)

        # footer
        f = tk.Frame(w, bg=p.bg)
        f.pack(fill="x", padx=14, pady=(0, 12))
        self.mode_chips = {}
        for mode, label in (("chat", "Chat"), ("act", "Act"), ("confirm", "Confirm"), ("point", "Point")):
            chip = tk.Label(f, text=label, font=SMALL_FONT, padx=10, pady=2, cursor="hand2")
            chip.pack(side="left", padx=(0, 4))
            chip.bind("<Button-1>", lambda _e, m=mode: app.set_mode(m))
            self.mode_chips[mode] = chip
        self.model_lbl = tk.Label(f, bg=p.bg, fg=p.muted, font=SMALL_FONT, cursor="hand2")
        self.model_lbl.pack(side="right")
        self.model_lbl.bind("<Button-1>", self._model_menu)
        self.think_chip = tk.Label(f, text="💭 Thinking", bg=p.bg, font=SMALL_FONT, cursor="hand2", padx=6)
        self.think_chip.pack(side="right")
        self.think_chip.bind("<Button-1>", lambda _e: app.toggle_reasoning())
        newc = tk.Label(f, text="New chat", bg=p.bg, fg=p.muted, font=SMALL_FONT, cursor="hand2")
        newc.pack(side="right", padx=10)
        newc.bind("<Button-1>", lambda _e: app.new_conversation())
        self.refresh_footer()

        self._enable_drop(w, self.text, self.entry, box)

        self.hwnd = hwnd_of(w)
        ex_style(self.hwnd, add=WS_EX_APPWINDOW, remove=WS_EX_TOOLWINDOW)  # a taskbar button, so minimize works
        dwm_chrome(self.hwnd, p.dark)
        self._applied: tuple[int, int] | None = None
        self.apply_size()
        w.bind("<Configure>", self._on_configure, add="+")
        w.withdraw()

    # ------------------------------------------------------------------ widgets
    def _icon(self, parent, glyph, cmd, tip=None):
        p = self.p
        lbl = tk.Label(parent, text=glyph, bg=p.bg, fg=p.muted, font=("Segoe UI Symbol", 12), cursor="hand2",
                       padx=6)
        lbl.pack(side="left")
        lbl.bind("<Button-1>", lambda _e: cmd())
        lbl.bind("<Enter>", lambda _e: lbl.configure(fg=p.accent))
        lbl.bind("<Leave>", lambda _e: lbl.configure(fg=p.muted))
        return lbl

    def _button(self, parent, text, cmd, primary=False):
        p = self.p
        b = tk.Label(parent, text=text, bg=p.accent if primary else p.surface2,
                     fg=p.on_accent if primary else p.fg, font=("Segoe UI Semibold", 10), padx=14, pady=5,
                     cursor="hand2")
        b.bind("<Button-1>", lambda _e: cmd())
        return b

    def draw_mic(self, on: bool, level: float = 0.0):
        p, c = self.p, self.mic
        c.delete("all")
        k = self.app.dpi
        c.scale("all", 0, 0, 1, 1)
        r = 14 + (min(1.0, level * 8) * 3 if on else 0)
        c.create_oval(17 - r, 17 - r, 17 + r, 17 + r, fill=p.danger if on else p.surface2, outline="")
        col = "#ffffff" if on else p.accent
        c.create_rectangle(14, 9, 20, 19, fill=col, outline=col)
        c.create_oval(14, 6, 20, 12, fill=col, outline=col)
        c.create_oval(14, 16, 20, 22, fill=col, outline=col)
        c.create_arc(10, 10, 24, 24, start=200, extent=140, style="arc", outline=col, width=2)
        c.create_line(17, 24, 17, 28, fill=col, width=2)
        c.scale("all", 0, 0, k, k)

    def _placeholder(self, show: bool):
        if show and not self.get_text():
            self.entry.delete("1.0", "end")
            self.entry.insert("1.0", self._placeholder_text())
            self.entry.configure(fg=self.p.muted)
            self._ph = True
        elif not show and self._ph:
            self.entry.delete("1.0", "end")
            self.entry.configure(fg=self.p.fg)
            self._ph = False

    def get_text(self) -> str:
        return "" if self._ph else self.entry.get("1.0", "end").strip()

    def set_text(self, text: str):
        self._placeholder(False)
        self.entry.delete("1.0", "end")
        self.entry.insert("1.0", text)
        self._autosize()

    def clear_text(self):
        self.entry.delete("1.0", "end")
        self._autosize()
        if self.app.root.focus_get() is not self.entry:
            self._placeholder(True)

    def _autosize(self):
        lines = int(self.entry.index("end-1c").split(".")[0])
        self.entry.configure(height=max(1, min(lines, 5)))

    def _key(self, _e):
        if self.app.listening:
            self.app.stop_listening(keep=False)

    def _enter(self, _e):
        text = self.get_text()
        if text or self.pending:
            self.app.submit(text, target=self.target)
        return "break"

    def set_target(self, task_id: int | None, auto: bool = False):
        self.target = task_id
        self._target_auto = auto
        self.render_steer(self.app.tasks.running())
        self._refresh_placeholder()

    def _placeholder_text(self) -> str:
        if self.target is not None:
            return f"Steer task #{self.target}…   e.g. “use Chrome instead” or “skip that step”"
        if self.app.settings.mode == "chat":
            return "Message Jarvis…   (Shift+Enter for a new line, 📎 or Ctrl+V to attach)"
        return PLACEHOLDER

    def _refresh_placeholder(self):
        if self._ph:
            self.entry.delete("1.0", "end")
            self.entry.insert("1.0", self._placeholder_text())

    def render_steer(self, running: list[Task]):
        """The 'Send to' chips and the Stop button, shown only while something runs."""
        p, bar = self.p, self.steer_bar
        running = [t for t in running if not t.chat]  # a chat answer can't be steered, only stopped
        chatting = any(t.chat for t in self.app.tasks.running())
        ids = [t.id for t in running]
        before = self.target
        if self._target_auto or (self.target is not None and self.target not in ids):
            self.target = ids[0] if len(ids) == 1 else None
            self._target_auto = True
        if self.target != before:
            self._refresh_placeholder()  # keep the hint in the box in step with where text goes
        sig = (tuple(ids), self.target, chatting, bool(self.pending))
        if sig == getattr(self, "_steer_sig", None):
            return  # nothing changed: leave the widgets alone, so the bar doesn't flicker
        self._steer_sig = sig
        for child in bar.winfo_children():
            child.destroy()
        if not running and not chatting:
            bar.pack_forget()
            return
        if not bar.winfo_ismapped():
            bar.pack(fill="x", padx=14, pady=(8, 0), before=self.attach_bar if self.pending else self.input_box)
        if not running:  # only a chat answer is being written
            tk.Label(bar, text="Writing an answer…", bg=p.bg, fg=p.muted, font=SMALL_FONT).pack(side="left")
            stop = tk.Label(bar, text="■ Stop", font=SMALL_FONT, padx=10, pady=2, cursor="hand2", bg=p.danger,
                            fg="#ffffff")
            stop.pack(side="right")
            stop.bind("<Button-1>", lambda _e: self.app.stop_all())
            return
        tk.Label(bar, text="SEND TO", bg=p.bg, fg=p.muted, font=("Bahnschrift", 9)).pack(side="left", padx=(0, 6))
        options = [(t.id, f"✎ Steer #{t.id}" if len(running) > 1 else "✎ Steer this task") for t in running[:4]]
        options.append((None, "+ New task"))
        for tid, label in options:
            on = tid == self.target
            chip = tk.Label(bar, text=label, font=SMALL_FONT, padx=8, pady=2, cursor="hand2",
                            bg=p.accent if on else p.surface2, fg=p.on_accent if on else p.muted)
            chip.pack(side="left", padx=(0, 4))
            chip.bind("<Button-1>", lambda _e, i=tid: self.set_target(i))
        stop = tk.Label(bar, text="■ Stop" if len(running) == 1 else "■ Stop all", font=SMALL_FONT, padx=10,
                        pady=2, cursor="hand2", bg=p.danger, fg="#ffffff")
        stop.pack(side="right")
        stop.bind("<Button-1>", lambda _e: self.app.stop_all())

    def _model_menu(self, e):
        p, s = self.p, self.app.settings
        m = tk.Menu(self.win, tearoff=0, bg=p.surface, fg=p.fg, activebackground=p.accent,
                    activeforeground=p.on_accent)
        current = "local" if s.provider == "local" else s.model
        for mid, label in MODELS.items():
            m.add_radiobutton(label=label, value=mid, variable=tk.StringVar(value=current),
                              command=lambda x=mid: self.app.set_model(x))
        m.add_separator()
        backend, _url, local_model = s.local_target()
        where = LOCAL_BACKENDS.get(backend, backend)
        models = [x for x in self.app.local_models if x.get("vision") is not False] or [{"id": local_model}]
        cur_local = f"local:{local_model}" if s.provider == "local" else current
        var = tk.StringVar(value=cur_local)
        for x in models:
            m.add_radiobutton(label=f"Local · {x['id']}  ({where}, free)", value=f"local:{x['id']}", variable=var,
                              command=lambda i=x["id"]: self.app.set_local_model(i))
        from .config import GEMINI_MODELS, get_gemini_key

        if get_gemini_key():
            m.add_separator()
            for gid, label in GEMINI_MODELS.items():
                m.add_radiobutton(label=f"{label} · screenshots go to Google", value=f"gemini:{gid}", variable=var,
                                  command=lambda g=gid: self.app.set_gemini(g))
            if s.provider == "gemini":
                var.set(f"gemini:{s.gemini_model}")
        self.app.refresh_local_models()  # for next time
        m.tk_popup(e.x_root, e.y_root)

    def refresh_footer(self):
        p, s = self.p, self.app.settings
        for mode, chip in self.mode_chips.items():
            on = mode == s.mode
            chip.configure(bg=p.accent if on else p.surface2, fg=p.on_accent if on else p.muted)
        fast = " ⚡" if s.fast_mode else ""
        self.think_chip.configure(fg=p.accent if s.show_reasoning else p.muted,
                                  text="💭 Thinking on" if s.show_reasoning else "💭 Thinking off")
        if s.provider == "gemini":
            self.model_lbl.configure(text=f"Gemini · {s.gemini_model.removeprefix('gemini-')} ▾")
        elif self.app.tasks.use_local():
            name = s.local_target()[2].split("/")[-1].split(":")[0]
            self.model_lbl.configure(text=f"Local · {name} ▾")
        else:
            self.model_lbl.configure(text=f"{SHORT_MODEL.get(s.model, s.model)}{fast} ▾")

    # ------------------------------------------------------------------ layout
    MIN_W, MIN_H = 480, 400  # default floor for a saved expanded size, before DPI scaling
    MIN_W_ANY, MIN_H_ANY = 340, 260  # the smallest the window can be dragged to

    def apply_size(self):
        """Size the panel. Only touches the window when something actually changed (re-sizing it on every
        refresh made it flicker while tasks ran)."""
        if self.win.state() == "zoomed":
            return  # maximized: Windows owns the size
        size = self.app.settings.panel_size
        fixed = bool(self.expanded and size)
        lines = 3 if fixed else (12 if self.expanded else 5)
        if int(self.text.cget("height")) != lines:
            self.text.configure(height=lines)
        glyph = "⤡" if self.expanded else "⤢"
        if self.expand_btn.cget("text") != glyph:
            self.expand_btn.configure(text=glyph)
        self.win.update_idletasks()
        _x0, _y0, aw, ah = self.app.work_area()
        if fixed:
            # A fixed size: let the transcript take whatever room is left, so the input never gets cut off.
            width = max(self.app.px(self.MIN_W_ANY), min(size[0], aw))
            height = max(self.app.px(self.MIN_H_ANY), min(size[1], ah - self.app.px(40)))
        else:
            width = self.app.px(600 if self.expanded else 440)
            height = self.win.winfo_reqheight()
        # never taller than the screen it is on, less the title bar and taskbar
        width = min(width, int(aw * 0.9))
        height = min(height, int(ah * 0.8))
        if (width, height) != (self.win.winfo_width(), self.win.winfo_height()):
            self._applied = (width, height)
            self.win.geometry(f"{width}x{height}")
        if int(str(self.confirm_text.cget("wraplength")) or 0) != width - 60:
            self.confirm_text.configure(wraplength=width - 60)

    def _on_configure(self, e):
        """The user dragged an edge: keep that size (and use it from now on)."""
        if e.widget is not self.win or self.win.state() != "normal" or not self.win.winfo_viewable():
            return
        size = (e.width, e.height)
        if self._applied and abs(size[0] - self._applied[0]) <= 2 and abs(size[1] - self._applied[1]) <= 2:
            return  # our own geometry() call
        if size == (self.win.winfo_reqwidth(), self.win.winfo_reqheight()):
            return
        self._applied = size
        self.text.configure(height=3)  # the transcript fills the rest, so the input never gets cut off
        self.confirm_text.configure(wraplength=max(100, e.width - 60))
        self.app.panel_moved = True
        if getattr(self, "_save_job", None):
            self.win.after_cancel(self._save_job)
        self._save_job = self.win.after(600, lambda: self._save_size(size))

    def _save_size(self, size):
        self._save_job = None
        s = self.app.settings
        s.panel_size = [size[0], size[1]]
        if not self.expanded:
            self.expanded = s.panel_expanded = True
            self.expand_btn.configure(text="⤡")
        s.save()

    def toggle_expand(self):
        self.expanded = not self.expanded
        self.app.settings.panel_expanded = self.expanded
        if self.win.state() == "zoomed":
            self.win.state("normal")
        self.app.settings.save()
        self.apply_size()
        self.app.place_panel()

    # ------------------------------------------------------------------ content
    def add(self, who: str, text: str, tag: str | None = None, files: list[str] | None = None,
            stream_id: int | None = None):
        t = self.text
        t.configure(state="normal")
        at_end = t.yview()[1] >= 0.999
        if who == "you":
            t.insert("end", "\nYOU\n", "you_l")
            if files:
                t.insert("end", "📎 " + ", ".join(files) + "\n", "files")
            if text:
                t.insert("end", text + "\n", "you")
        elif who == "jarvis":
            if stream_id is not None and f"st{stream_id}" in t.mark_names():
                # replace the plain text that streamed in with the formatted reply, in the same place
                t.delete(f"st{stream_id}", f"se{stream_id}")
                t.mark_set(f"se{stream_id}", f"st{stream_id}")
                self._insert_reply(f"se{stream_id}", text)
                t.mark_unset(f"st{stream_id}", f"se{stream_id}")
            else:
                t.insert("end", "\nJARVIS\n" if not tag else f"\nJARVIS · {tag}\n", "j_l")
                self._insert_reply("end", text)
        elif who == "error":
            t.insert("end", "\nJARVIS\n" if not tag else f"\nJARVIS · {tag}\n", "j_l")
            t.insert("end", text + "\n", "err")
        else:
            t.insert("end", text + "\n", "sys")
        # keep the transcript bounded
        if int(t.index("end-1c").split(".")[0]) > 3000:
            t.delete("1.0", "500.0")
        if at_end or who == "you":
            t.see("end")
        t.configure(state="disabled")

    def _insert_reply(self, where: str, text: str):
        """A Jarvis reply with its formatting, then a small Copy link."""
        from .richtext import segments

        t = self.text
        for piece, tags in segments(text):
            t.insert(where, piece, tags)
        self._copy_n += 1
        ctag = f"copy{self._copy_n}"
        t.insert(where, "\n⧉ Copy", ("copy", ctag))
        t.insert(where, "\n", "j")
        t.tag_bind(ctag, "<Button-1>", lambda _e, s=text, c=ctag: self._copy(s, c))
        t.tag_bind(ctag, "<Enter>", lambda _e: t.configure(cursor="hand2"))
        t.tag_bind(ctag, "<Leave>", lambda _e: t.configure(cursor="arrow"))

    def _copy(self, text: str, ctag: str | None = None):
        self.app.root.clipboard_clear()
        self.app.root.clipboard_append(text)
        if ctag:
            t = self.text
            r = t.tag_ranges(ctag)
            if r:
                t.configure(state="normal")
                t.delete(r[0], r[1])
                t.insert(r[0], "✓ Copied", ("copy", ctag))
                t.configure(state="disabled")
                self.app.root.after(1500, lambda: self._uncopy(ctag))

    def _uncopy(self, ctag: str):
        t = self.text
        r = t.tag_ranges(ctag)
        if r:
            t.configure(state="normal")
            t.delete(r[0], r[1])
            t.insert(r[0], "⧉ Copy", ("copy", ctag))
            t.configure(state="disabled")

    def _copy_selection(self):
        try:
            self._copy(self.text.get("sel.first", "sel.last"))
        except tk.TclError:
            pass
        return "break"

    def _transcript_menu(self, e):
        p = self.p
        m = tk.Menu(self.win, tearoff=0, bg=p.surface, fg=p.fg, activebackground=p.accent,
                    activeforeground=p.on_accent)
        m.add_command(label="Copy", command=self._copy_selection)
        m.add_command(label="Copy the whole chat", command=lambda: self._copy(self.text.get("1.0", "end").strip()))
        m.add_separator()
        m.add_command(label="New chat", command=self.app.new_conversation)
        m.tk_popup(e.x_root, e.y_root)

    def _open_link(self, e):
        idx = self.text.index(f"@{e.x},{e.y}")
        url = next((tg[4:] for tg in self.text.tag_names(idx) if tg.startswith("url:")), "")
        if url.startswith(("http://", "https://")):
            import webbrowser

            webbrowser.open(url)

    def clear_transcript(self):
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.configure(state="disabled")

    # -- streaming replies (chat mode)
    def stream_begin(self, sid: int, tag: str | None = None):
        t = self.text
        t.configure(state="normal")
        t.insert("end", "\nJARVIS\n" if not tag else f"\nJARVIS · {tag}\n", "j_l")
        t.mark_set(f"st{sid}", "end-1c")
        t.mark_gravity(f"st{sid}", "left")
        t.mark_set(f"se{sid}", "end-1c")
        t.mark_gravity(f"se{sid}", "right")
        t.insert(f"se{sid}", "\n", "j")
        t.mark_set(f"se{sid}", f"se{sid} -1c")
        t.see("end")
        t.configure(state="disabled")

    def stream_append(self, sid: int, delta: str):
        t = self.text
        if f"se{sid}" not in t.mark_names():
            self.stream_begin(sid)
        at_end = t.yview()[1] >= 0.999
        t.configure(state="normal")
        t.insert(f"se{sid}", delta, ("j", "stream"))
        t.configure(state="disabled")
        if at_end:
            t.see("end")

    # -- attachments
    def attach(self, atts: list, errors: list[str] | None = None):
        from .attachments import MAX_FILES

        for a in atts:
            if len(self.pending) >= MAX_FILES:
                errors = (errors or []) + [f"Up to {MAX_FILES} attachments per message."]
                break
            self.pending.append(a)
        self.render_attachments()
        if errors:
            self.app.notify(" ".join(dict.fromkeys(errors)), error=True)
        self.entry.focus_set()
        self._placeholder(False)

    def attach_files(self):
        from tkinter import filedialog

        from .attachments import AttachmentError, load

        paths = filedialog.askopenfilenames(
            parent=self.win, title="Attach to your message",
            filetypes=[("Pictures, PDFs, Office and text", "*.png *.jpg *.jpeg *.gif *.webp *.bmp *.pdf *.docx "
                        "*.xlsx *.pptx *.txt *.md *.csv *.json *.log *.py *.html *.xml"), ("All files", "*.*")])
        self.win.attributes("-topmost", True)
        self.attach_paths(list(paths))

    def attach_paths(self, paths: list[str]):
        from .attachments import AttachmentError, load

        atts, errors = [], []
        for path in paths:
            try:
                atts.append(load(path))
            except (AttachmentError, OSError) as e:
                errors.append(str(e))
        if atts or errors:
            self.attach(atts, errors)

    def attach_screen(self):
        """A picture of the screen right now (Jarvis hides itself from it)."""
        from .attachments import from_image

        try:
            img = self.app.screen.grab()
        except Exception as e:
            self.app.notify(f"Couldn't take a screenshot: {e}", error=True)
            return
        self.attach([from_image(img, time.strftime("screen %H.%M.%S.png"))])

    def _paste(self, _e):
        from .attachments import from_clipboard

        got = from_clipboard()
        if got is None:
            return None  # ordinary text paste
        atts, errors = got
        self.attach(atts, errors)
        return "break"

    def take_attachments(self) -> list:
        atts, self.pending = self.pending, []
        self.render_attachments()
        return atts

    def render_attachments(self):
        p = self.p
        for child in self.attach_bar.winfo_children():
            child.destroy()
        if not self.pending:
            self.attach_bar.pack_forget()
            return
        self.attach_bar.pack(fill="x", padx=14, pady=(8, 0), before=self.input_box)
        for i, a in enumerate(self.pending):
            chip = tk.Frame(self.attach_bar, bg=p.surface2)
            chip.pack(side="left", padx=(0, 6), pady=2)
            name = a.name if len(a.name) <= 26 else a.name[:24] + "…"
            tk.Label(chip, text=a.label.replace(a.name, name), bg=p.surface2, fg=p.fg, font=SMALL_FONT,
                     padx=6).pack(side="left")
            x = tk.Label(chip, text="✕", bg=p.surface2, fg=p.muted, font=SMALL_FONT, cursor="hand2", padx=4)
            x.pack(side="left")
            x.bind("<Button-1>", lambda _e, k=i: self._unattach(k))

    def _unattach(self, k: int):
        if 0 <= k < len(self.pending):
            self.pending.pop(k)
        self.render_attachments()

    def _enable_drop(self, *widgets):
        """Drag files from File Explorer onto the panel (needs tkdnd; skipped quietly if it's missing)."""
        try:
            from tkinterdnd2 import DND_FILES, TkinterDnD

            TkinterDnD._require(self.app.root)
        except Exception:
            return
        for wdg in widgets:
            try:
                wdg.drop_target_register(DND_FILES)
                wdg.dnd_bind("<<Drop>>", self._drop)
            except Exception:
                pass

    def _drop(self, e):
        self.attach_paths(list(self.app.root.tk.splitlist(e.data)))
        return e.action

    def add_note(self, kind: str, text: str, prefix: str = ""):
        """One line of Jarvis's reasoning (think/say), an action (act) or a failed step (error)."""
        t = self.text
        at_end = t.yview()[1] >= 0.999
        glyph, tag = {"think": ("💭", "think"), "say": ("💬", "think"), "act": ("→", "act"),
                      "error": ("⚠", "note_err")}.get(kind, ("·", "think"))
        t.configure(state="normal")
        t.insert("end", f"{prefix}{glyph} {text}\n", tag)
        if int(t.index("end-1c").split(".")[0]) > 400:
            t.delete("1.0", "100.0")
        if at_end:
            t.see("end")  # don't yank the view down while someone is reading further up
        t.configure(state="disabled")

    def render_tasks(self, tasks: list[Task]):
        """The task cards. Widgets are kept and updated in place (rebuilding them every tick made the panel flicker)."""
        p = self.p
        tasks = [t for t in tasks if not getattr(t, "chat", False)]  # chat messages live in the transcript
        shown = [t for t in tasks if t.status == "running"]
        if self.expanded:
            shown += [t for t in tasks if t.status != "running"][: max(0, 6 - len(shown))]
        shown.sort(key=lambda x: x.id)
        repeats = self.app.repeater.active()
        if not hasattr(self, "cards"):
            self.cards: dict[int, TaskCard] = {}
            self.repeat_rows: dict[int, RepeatRow] = {}
            self.tasks_title = tk.Label(self.tasks_frame, text="TASKS", bg=p.bg, fg=p.accent, font=("Bahnschrift", 9))
        want_title = bool(shown or repeats)
        if want_title != bool(self.tasks_title.winfo_ismapped()):
            if want_title:
                self.tasks_title.pack(anchor="w", pady=(8, 2))
            else:
                self.tasks_title.pack_forget()
        # repeats
        ids = [r.id for r in repeats]
        for rid in [i for i in self.repeat_rows if i not in ids]:
            self.repeat_rows.pop(rid).frame.destroy()
        for r in repeats:
            row = self.repeat_rows.get(r.id)
            if row is None:
                row = self.repeat_rows[r.id] = RepeatRow(self, r)
            row.update(r)
        # task cards
        ids = [t.id for t in shown]
        for tid in [i for i in self.cards if i not in ids]:
            self.cards.pop(tid).frame.destroy()
        added = False
        for t in shown:
            if t.id not in self.cards:
                self.cards[t.id] = TaskCard(self, t)
                added = True
        if added:  # keep the cards in order: repeats first, then tasks by number
            for row in self.repeat_rows.values():
                row.frame.pack_forget()
            for card in self.cards.values():
                card.frame.pack_forget()
            for row in self.repeat_rows.values():
                row.frame.pack(fill="x", pady=2)
            for tid in ids:
                self.cards[tid].frame.pack(fill="x", pady=2)
        spin = "◐◓◑◒"[int(time.monotonic() * 4) % 4]
        for t in shown:
            self.cards[t.id].update(t, spin, self.app.settings.show_reasoning, self.expanded)

    def show_confirm(self, text: str | None):
        if text:
            self.confirm_text.configure(text=text)
            self.confirm.pack(fill="x", padx=14, pady=(8, 0), before=self.input_box)
        else:
            self.confirm.pack_forget()
        self.apply_size()


class JarvisApp:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.q: queue.Queue = queue.Queue()
        self.root = tk.Tk()
        self.root.withdraw()
        # Tk is DPI aware here, so sizes are physical pixels. Tk would scale everything for the main display, which
        # is far too big on a 100% screen beside a 150% laptop. Scale for the screen Jarvis sits on instead, times
        # the user's Interface size.
        self.dpi = self.ui_scale(settings)
        self.root.tk.call("tk", "scaling", self.dpi * 96 / 72)
        self.p: Palette = palette(settings.theme, settings.appearance)
        self.screen = Screen(settings.screenshot_long_edge)
        self.desktop = Desktop()
        self.tasks = TaskManager(settings, self.screen, self, self.desktop)
        self.repeater = Repeater(self._start_repeat_run,
                                 lambda tid: tid in self.tasks.tasks and self.tasks.tasks[tid].status == "running")
        self.voice = Voice(settings.whisper_model)
        self.speaker = Speaker(settings, on_state=lambda on: self.post(self._speaking, on))
        self.listening = False
        self.speaking = False
        self.rec_stop = threading.Event()
        self.prev_foreground = 0
        self.panel_moved = False
        self._capture_hidden = False
        self._confirms: list[tuple[int, str, threading.Event, list]] = []
        self.local_models: list[dict] = []
        self.esc = EscWatcher(self.desktop.stop_all, self.desktop.injecting)
        self.esc.start()
        self.hotkey_thread: HotkeyThread | None = None
        self.tray = None
        self.avatar: Avatar | None = None
        self.bubble: Bubble | None = None
        self.panel: Panel | None = None
        self.overlay = Overlay(self, self.screen.geometry)
        self.desktop.is_ours = self._is_ours
        self.desktop.set_passthrough = self._passthrough
        self.screen.before_grab = lambda: self._hide_from_capture(True)
        self.screen.after_grab = lambda: self._hide_from_capture(False)
        self.build()

    # ------------------------------------------------------------------ building and theming
    def build(self):
        s = self.settings
        g = self.screen.geometry
        size = self.px(s.avatar_size)
        x, y = s.avatar_x, s.avatar_y
        self.avatar = Avatar(self, self.root, self.p, size, max(0, x), max(0, y))
        aw, ah = self.avatar.w, self.avatar.h
        if x < 0 or y < 0:
            x, y = g.left + g.width - aw - self.px(24), g.top + g.height - ah - self.px(90)
        else:  # keep a saved position on screen (the orb grew a mic, or a monitor went away)
            vl, vt, vw, vh = virtual_screen()
            x = min(max(x, vl), vl + vw - aw)
            y = min(max(y, vt), vt + vh - ah)
        self.avatar.win.geometry(f"+{x}+{y}")
        self.avatar.listening = self.listening
        # Clicking the orb or its mic must not take the keyboard from the app you're working in.
        ex_style(hwnd_of(self.avatar.win), add=WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
        self.bubble = Bubble(self.root, self.p, self.dpi)
        ex_style(hwnd_of(self.bubble.win), add=WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
        self.panel = Panel(self)
        self.overlay.win.update_idletasks()
        self.apply_capture()
        self.refresh()

    def rebuild(self):
        """Apply a new theme or size: recreate the avatar and panel, keep the transcript."""
        transcript = self.panel.text.get("1.0", "end-1c") if self.panel else ""
        visible = self.panel_visible()
        if self.avatar:
            self.avatar.destroy()
        if self.bubble:
            self.bubble.destroy()
        if self.panel:
            self.panel.win.destroy()
        self.p = palette(self.settings.theme, self.settings.appearance)
        self.build()
        if transcript.strip():
            self.panel.add("sys", transcript.strip()[-4000:])
        if visible:
            self.show_panel(listen=False)

    @staticmethod
    def ui_scale(settings: Settings) -> float:
        x, y = settings.avatar_x, settings.avatar_y
        if x < 0 or y < 0:
            x, y = 1, 1  # the main display
        _area, scale = monitor_at(x, y)
        return max(0.6, scale * settings.ui_size_pct / 100)

    def work_area(self) -> tuple[int, int, int, int]:
        """The usable part of the screen the panel (or else the avatar) is on."""
        try:
            if self.panel and self.panel.win.winfo_viewable():
                w = self.panel.win
                return monitor_at(w.winfo_rootx() + w.winfo_width() // 2, w.winfo_rooty() + 10)[0]
            if self.avatar:
                return monitor_at(self.avatar.win.winfo_x() + 10, self.avatar.win.winfo_y() + 10)[0]
        except tk.TclError:
            pass
        return monitor_at(1, 1)[0]

    def close_requested(self):
        """The panel's ✕: quit Jarvis, after a warning if anything is still running."""
        running = [t for t in self.tasks.tasks.values() if t.status == "running" and not getattr(t, "chat", False)]
        repeats = self.repeater.active()
        if running or repeats:
            parts = []
            if running:
                parts.append(f"{len(running)} task{'s are' if len(running) != 1 else ' is'} still running")
            if repeats:
                parts.append(f"{len(repeats)} repeat{'s are' if len(repeats) != 1 else ' is'} scheduled")
            msg = " and ".join(parts) + ". Quitting Jarvis stops " + ("them" if len(running) + len(repeats) > 1
                                                                       else "it") + ".\n\nQuit anyway?"
            from tkinter import messagebox
            if not messagebox.askyesno(f"Quit {APP_NAME}?", msg, icon="warning", default="no",
                                       parent=self.panel.win if self.panel else self.root):
                return
        self.quit()

    def px(self, value: float) -> int:
        return int(round(value * self.dpi))

    def apply_window_chrome(self, win: tk.Toplevel):
        win.update_idletasks()
        h = hwnd_of(win)
        dwm_chrome(h, self.p.dark)
        if not self.settings.show_in_screen_share:
            exclude_from_capture(h, True)

    def our_hwnds(self) -> list[int]:
        out = [self.overlay.hwnd]
        if self.panel:
            out.append(self.panel.hwnd)
        if self.avatar:
            out.append(hwnd_of(self.avatar.win))
        if self.bubble:
            out.append(hwnd_of(self.bubble.win))
        return [h for h in out if h]

    def apply_capture(self):
        hide = not self.settings.show_in_screen_share
        hwnds = self.our_hwnds()
        self.desktop.our_windows = set(hwnds)
        for h in hwnds:
            exclude_from_capture(h, hide)
        # The pointer overlay always stays out of captures.
        exclude_from_capture(self.overlay.hwnd, True)

    def _hide_from_capture(self, hide: bool):
        """Keep Jarvis out of its own screenshots even when it's shown in screen shares.

        Switching capture on and off around every screenshot made the windows flicker, so they're left out of
        captures from a task's first screenshot until no task is running (see refresh), and shown again after.
        """
        if not self.settings.show_in_screen_share or not hide or self._capture_hidden:
            return
        self._capture_hidden = True
        for h in self.our_hwnds():
            exclude_from_capture(h, True)
        time.sleep(0.05)

    def _show_in_capture_again(self):
        if self._capture_hidden and not self.tasks.running():
            self._capture_hidden = False
            if self.settings.show_in_screen_share:
                for h in self.our_hwnds():
                    exclude_from_capture(h, False)

    def _passthrough(self, on: bool):
        """While a task uses the mouse, clicks go through Jarvis's windows to the app underneath."""
        for h in self.our_hwnds():
            if h == self.overlay.hwnd:
                continue
            if on:
                ex_style(h, add=WS_EX_LAYERED | WS_EX_TRANSPARENT)
            else:
                ex_style(h, remove=WS_EX_TRANSPARENT)

    def _is_ours(self, x: int, y: int) -> bool:
        for h in self.our_hwnds():
            if h == self.overlay.hwnd or not is_visible(h):
                continue
            l, t, r, b = window_rect(h)
            if l <= x < r and t <= y < b:
                return True
        return False

    # ------------------------------------------------------------------ thread plumbing
    def post(self, fn, *args):
        self.q.put((fn, args))

    def _pump(self):
        try:
            while True:
                fn, args = self.q.get_nowait()
                try:
                    fn(*args)
                except Exception:
                    import traceback

                    traceback.print_exc()
        except queue.Empty:
            pass
        self.root.after(30, self._pump)

    def _heartbeat(self):
        if self.tasks.running():
            self.refresh()
        self.root.after(250, self._heartbeat)

    def _repeat_tick(self):
        """Once a second: start repeat runs that are due; Esc twice (or taking over the mouse) stops repeats."""
        try:
            if self.repeater.active() and self.desktop.stop_all.is_set():
                n = self.repeater.stop_all()
                self.notify(f"Stopped repeating ({n} repeat{'s' if n != 1 else ''}).")
            for note in self.repeater.tick():
                self.notify(note)
            if self.repeater.active() and self.panel_visible() and not self.tasks.running():
                self.refresh()  # keep the "next in" countdown moving
        finally:
            self.root.after(1000, self._repeat_tick)

    def _start_repeat_run(self, text: str):
        result = self.tasks.submit(text, fresh=True)
        if isinstance(result, str):
            return result
        self.panel.add("you", f"↻ {text}")
        self.esc.active.set()
        self.refresh()
        return result.id

    # ------------------------------------------------------------------ called by tasks (worker threads)
    def changed(self):
        self.post(self.refresh)

    def point(self, x: int, y: int, label: str):
        hold = 6000 if self.settings.mode == "point" else 1200
        self.post(self.overlay.point, x, y, label, hold)
        # A moment to see where it's about to act (shorter when it only borrows the pointer for an instant).
        time.sleep(0.05 if self.settings.mode == "point" else (0.1 if self.settings.share_mouse else 0.18))

    def confirm(self, task_id: int, summary: str) -> bool:
        ev, box = threading.Event(), [False]
        self._confirms.append((task_id, summary, ev, box))
        self.post(self._show_next_confirm)
        while not ev.wait(0.1):
            task = self.tasks.tasks.get(task_id)
            if self.desktop.stop_all.is_set() or (task and task.agent.stop.is_set()):
                self._confirms = [c for c in self._confirms if c[2] is not ev]
                self.post(self._show_next_confirm)
                return False
        return box[0]

    def task_done(self, task: Task):
        self.post(self._task_done, task)

    def note(self, task: Task, kind: str, text: str):
        """A running task's reasoning or action (worker thread): write it into the panel as it happens."""
        if self.settings.show_reasoning:
            self.post(self._note, task.id, kind, text)

    def _note(self, task_id: int, kind: str, text: str):
        if not self.panel:
            return
        task = self.tasks.tasks.get(task_id)
        if task is not None and task.chat:
            self.panel.add_note(kind, text)  # a chat answer's reasoning goes above the answer in the transcript
            return
        # A task's steps live on its card, with the task, and in the callout by the character.
        self.panel.render_tasks(self.tasks.recent())
        self._progress_bubble(self.tasks.running())

    def toggle_reasoning(self):
        s = self.settings
        s.show_reasoning = not s.show_reasoning
        s.save()
        self.panel.refresh_footer()
        self.notify("I'll write what I'm thinking and doing here as I work." if s.show_reasoning
                    else "Okay, I'll only show my answers.")

    # ------------------------------------------------------------------ UI-thread reactions
    def refresh(self):
        running = self.tasks.running()
        n = len(running)
        if self.avatar:
            self.avatar.badge = n if n > 1 else 0
            if self.listening:
                self.avatar.set_state("listening")
            elif n:
                self.avatar.set_state("working")
            elif self.speaking:
                self.avatar.set_state("speaking")
            else:
                self.avatar.set_state("idle")
        if self.panel:
            if self.listening:
                status = "Listening…"
            elif n == 1:
                status = f"{running[0].progress[:80]}   ·   Esc twice to stop"
            elif n > 1:
                status = f"{n} tasks running   ·   Esc twice stops all"
            elif self.speaking:
                status = "Speaking…"
            else:
                if self.tasks.use_local():
                    status = "Online · local model"
                else:
                    status = "Online · ready" if (get_api_key() or self.settings.demo) else "Add an API key in Settings"
            self.panel.status.set(status)
            self.panel.render_tasks(self.tasks.recent())
            self.panel.render_steer(running)
            self.panel.refresh_footer()
            self.panel.apply_size()
            if self.panel_visible():
                self.place_panel()  # grow upwards from the avatar, never off the bottom of the screen
        self._progress_bubble(running)
        if not running:
            self.esc.active.clear()
            self._show_in_capture_again()

    def _progress_bubble(self, running: list[Task]):
        """With the panel closed, keep a live note by the orb of what Jarvis is doing, so you know it's on it."""
        if not running or self.listening or self.panel_visible():
            if getattr(self, "_last_progress", "") and not running and self.bubble:
                self.bubble.hide()  # e.g. the task was stopped: take the progress note away
            self._last_progress = ""
            return
        if time.monotonic() < getattr(self, "_hold_bubble_until", 0.0):
            return  # let the answer that was just shown be read first
        if len(running) == 1:
            t = running[0]
            text = f"{t.title}\n{callout(t, self.settings.show_reasoning)}"
        else:
            lines = [f"#{t.id} {t.title[:30]}: {(last_step(t, 'think') if self.settings.show_reasoning else '') or t.detail[:40] or 'starting'}"[:110]
                     for t in running[:4]]
            text = f"{len(running)} tasks running\n" + "\n".join(lines)
        if text != getattr(self, "_last_progress", ""):
            self._last_progress = text
            self.say_in_bubble(text, ms=0, on_stop=self.stop_all)

    def _task_done(self, task: Task):
        tag = f"#{task.id}" if len(self.tasks.tasks) > 1 and not task.chat else None
        streamed = f"st{task.id}" in self.panel.text.mark_names()
        if task.status == "failed":
            if streamed:
                self.panel.text.mark_unset(f"st{task.id}", f"se{task.id}")
            self.panel.add("error", task.reply, tag)
            self.avatar.alert()
        else:
            self.panel.add("jarvis", task.reply, tag, stream_id=task.id if streamed else None)
        for note in task.learned:
            self.panel.add("sys", f"🧠 Remembered: {note}   (see or edit under 🧠)")
        if task.status != "stopped":
            from .richtext import plain

            short = plain(task.reply)
            short = short if len(short) <= 320 else short[:300].rsplit(" ", 1)[0] + "… (more in the panel)"
            text = f"{tag}  {short}" if tag else short
            ms = min(20000, 6000 + 60 * len(task.reply))
            self._last_progress = ""
            self._hold_bubble_until = time.monotonic() + ms / 1000
            self.say_in_bubble(text, error=task.status == "failed", ms=ms)
        if task.status != "stopped":
            from .richtext import plain

            prefix = f"Task {task.id}. " if self.tasks.running_count() or len(self.tasks.running()) else ""
            spoken = plain(task.reply)
            if len(spoken) > 700:  # long chat answers: read the start, the rest is in the panel
                spoken = spoken[:600].rsplit(" ", 1)[0] + "… The rest is in the panel."
            self.speaker.say(prefix + spoken)
        self.refresh()

    def _speaking(self, on: bool):
        self.speaking = on
        self.refresh()

    def _show_next_confirm(self):
        if not self.panel:
            return
        if self._confirms:
            task_id, summary, _ev, _box = self._confirms[0]
            who = f"Task #{task_id} wants to" if len(self.tasks.tasks) > 1 else "Jarvis wants to"
            self.panel.show_confirm(f"{who}: {summary}")
            self.show_panel(listen=False)
            self.panel.win.bind("<Return>", lambda _e: self.answer_confirm(True))
        else:
            self.panel.show_confirm(None)
            self.panel.win.unbind("<Return>")

    def answer_confirm(self, allowed: bool):
        if not self._confirms:
            return
        _task_id, _summary, ev, box = self._confirms.pop(0)
        box[0] = allowed
        ev.set()
        if allowed:
            bring_to_front(self.prev_foreground)
        self._show_next_confirm()

    # ------------------------------------------------------------------ panel and avatar
    def panel_visible(self) -> bool:
        return bool(self.panel and self.panel.win.winfo_viewable())

    def place_panel(self):
        if self.panel_moved and self.panel_visible():
            return
        pw = self.panel.win
        pw.update_idletasks()
        # A user-sized panel is bigger than it asks for, so place it by its real size, or it hangs off the screen.
        w = max(pw.winfo_reqwidth(), pw.winfo_width())
        h = max(pw.winfo_reqheight(), pw.winfo_height()) + self.px(32)  # and the title bar
        ax, ay = self.avatar.win.winfo_x(), self.avatar.win.winfo_y()
        aw = self.avatar.w
        # the screen the avatar is on, which may not be the main one
        gl, gt, gw, gh = monitor_at(ax + aw // 2, ay + aw // 2)[0]
        x = ax - w - 8 if ax - w - 8 > gl else ax + aw + 8
        y = min(max(gt + 10, ay + aw - h), gt + gh - h - self.px(8))
        x = max(gl, min(x, gl + gw - w))
        y = max(gt, y)
        if (pw.winfo_x(), pw.winfo_y()) != (x, y):
            pw.geometry(f"+{x}+{y}")

    def show_panel(self, listen: bool | None = None):
        fg = foreground_window()
        if fg and fg not in self.our_hwnds():
            self.prev_foreground = fg
        if not self.panel_visible():
            self.panel_moved = False
            self.place_panel()
        if self.bubble:
            self.bubble.hide()
        self.panel.win.deiconify()
        self.panel.win.attributes("-topmost", True)
        self.panel.win.lift()
        self.panel.win.focus_force()
        self.panel.entry.focus_set()
        if listen is None:
            listen = self.settings.voice
        if listen and not self.listening:
            self.start_listening()

    def minimize(self):
        self.stop_listening(keep=False)
        if self.panel:
            self.panel.win.withdraw()

    def on_avatar_click(self):
        if self.panel_visible():
            self.minimize()
        else:
            self.show_panel(listen=False)

    def on_avatar_double(self):
        self.show_panel(listen=True)

    def on_avatar_mic(self):
        """The mic beside the orb: talk to Jarvis without opening the panel. Click again to finish."""
        if self.listening:
            self.stop_listening(keep=True)
            return
        fg = foreground_window()
        if fg and fg not in self.our_hwnds():
            self.prev_foreground = fg
        self.start_listening()

    def say_in_bubble(self, text: str, error: bool = False, ms: int = 7000, on_stop=None):
        """Show a short message beside the avatar, only while the panel is closed."""
        if not self.bubble or not self.avatar or self.panel_visible():
            return
        if len(text) > 400:
            text = text[:400].rstrip() + "…"
        a = self.avatar.win
        self.bubble.show(text, (a.winfo_x() + self.avatar.w, a.winfo_y() + self.px(4)), ms=ms,
                         color=self.p.danger if error else None, on_stop=on_stop)

    def notify(self, text: str, error: bool = False):
        """A system message: into the transcript, and beside the avatar when the panel is closed."""
        self.panel.add("sys", text)
        self.say_in_bubble(text, error=error)

    def on_avatar_moved(self):
        if self.bubble:
            self.bubble.hide()
        if self.panel_visible() and not self.panel_moved:
            self.place_panel()

    def save_avatar_position(self, x: int, y: int):
        self.settings.avatar_x, self.settings.avatar_y = x, y
        self.settings.save()

    def save_panel_position(self):
        pass

    def on_hotkey(self):
        if self.listening:
            self.stop_listening(keep=True)
        elif self.panel_visible() and not self.panel.get_text() and not self._confirms:
            self.minimize()
        else:
            self.show_panel()

    # ------------------------------------------------------------------ voice
    def toggle_listen(self):
        if self.listening:
            self.stop_listening(keep=True)
        else:
            self.start_listening()

    def start_listening(self):
        if not self.settings.voice:
            self.notify("Voice is off. Turn it on in Settings > Voice.")
            return
        if self.voice.error:
            self.notify(self.voice.error, error=True)
            return
        self.speaker.stop()
        self.listening = True
        self.rec_stop.clear()
        self._keep_audio = True
        self.panel.draw_mic(True)
        self.avatar.listening = True
        self.say_in_bubble("Listening…  click the mic again when you're done", ms=0)
        self.refresh()
        threading.Thread(target=self._listen_worker, daemon=True).start()

    def stop_listening(self, keep: bool = True):
        if self.listening:
            self._keep_audio = keep
            self.rec_stop.set()

    def _listen_worker(self):
        try:
            audio = self.voice.record(self.rec_stop, on_level=lambda lvl: self.post(self._level, lvl))
            if not getattr(self, "_keep_audio", True):
                self.post(self._listen_done, "", "")
                return
            self.post(self._transcribing)
            text = self.voice.transcribe(audio)
            self.post(self._listen_done, text, "" if text else "I didn't catch that. Try again, or type it.")
        except VoiceUnavailable as e:
            self.voice.error = str(e)
            self.post(self._listen_done, "", str(e))
        except Exception as e:
            self.post(self._listen_done, "", f"Voice error: {e}")

    def _transcribing(self):
        self.panel.status.set("Transcribing…")
        self.say_in_bubble("Transcribing…", ms=0)

    def _level(self, lvl: float):
        if self.listening:
            self.avatar.level = lvl
            self.panel.draw_mic(True, lvl)

    def _listen_done(self, text: str, message: str):
        self.listening = False
        self.avatar.level = 0
        self.avatar.listening = False
        self.panel.draw_mic(False)
        if self.bubble:
            self.bubble.hide()
        if message:
            self.notify(message)
        self.refresh()
        if text:
            self.submit(text, target=self.panel.target)
            self.refresh()

    # ------------------------------------------------------------------ requests
    def submit(self, text: str, target: int | None = None):
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        if not lines and self.panel.pending:
            lines = ["Have a look at what I attached."]
            text = lines[0]
        if not lines:
            return
        requests = split_requests(text) or lines
        self.stop_listening(keep=False)
        said = " ".join(text.lower().split()).strip(" .!")
        if said in STOP_WORDS and (self.tasks.running() or self.repeater.active()):
            self.panel.clear_text()
            self.panel.add("you", text.strip())
            self.stop_all()
            self.notify("Stopped.")
            return
        if target is not None and self.tasks.running() and self.tasks.steer(target, text.strip(),
                                                                             self.panel.pending or None):
            files = [a.name for a in self.panel.take_attachments()]
            self.panel.clear_text()
            self.panel.add("you", f"✎ #{target}  {text.strip()}", files=files)
            self.say_in_bubble(f"Got it, I'll use that at the next step:\n“{text.strip()}”", ms=5000)
            self.refresh()
            return
        if len(lines) == 1 and lines[0].lower() in ("new", "start over", "reset", "new chat"):
            self.new_conversation()
            self.panel.clear_text()
            return
        if len(lines) == 1 and not self.panel.pending and self.memory_command(lines[0]):
            self.panel.clear_text()
            return
        if not get_api_key() and not self.settings.demo and self.settings.provider == "claude":
            self.notify("Add an Anthropic API key first (Settings > AI), or turn on Demo mode.", error=True)
            self.open_settings(tab="AI")
            return
        self.panel.clear_text()
        atts = self.panel.take_attachments()
        if self.settings.mode == "chat":
            # Chat mode: the whole message is one chat turn, lines and all.
            result = self.tasks.submit(text.strip(), attachments=atts)
            if isinstance(result, str):
                self.panel.pending = atts
                self.panel.render_attachments()
                self.panel.set_text(text.strip())
                self.notify(result)
                return
            self.panel.add("you", text.strip(), files=[a.name for a in atts])
            self.esc.active.set()
            self.refresh()
            return
        started = 0
        for i, line in enumerate(requests):
            if "\n" not in line and is_stop_command(line):
                n = self.repeater.stop_all()
                self.panel.add("you", line)
                self.notify(f"Stopped repeating ({n} repeat{'s' if n != 1 else ''})." if n else "Nothing is repeating.")
                continue
            rep = parse_request(line)
            if rep:
                task_text, interval, count = rep
                if not self.tasks.running():
                    self.desktop.stop_all.clear()  # an earlier Esc-twice mustn't cancel this new repeat
                job = self.repeater.add(task_text, interval, count)
                self.panel.add("you", line)
                short = " ".join(task_text.split())
                short = short if len(short) <= 60 else short[:59] + "…"
                self.notify(f"Okay, I'll do “{short}” {job.describe()}. Say “stop repeating”, press ■, "
                            "or press Esc twice to stop.")
                started += 1
                continue
            mine = atts if started == 0 else []  # attachments go with the first request
            result = self.tasks.submit(line, fresh=i > 0, attachments=mine)
            if isinstance(result, str):
                self.notify(result)
                break
            started += 1
            self.panel.add("you", line if len(requests) == 1 and len(self.tasks.tasks) <= 1 else f"#{result.id}  {line}",
                           files=[a.name for a in mine])
        if started:
            self.esc.active.set()
            # Give the keyboard back to the app the person was using.
            bring_to_front(self.prev_foreground)
        self.refresh()

    def stop_all(self):
        self.repeater.stop_all()
        self.tasks.stop_all()
        self.speaker.stop()

    def new_conversation(self):
        self.tasks.new_conversation()
        if self.settings.mode == "chat" and not self.tasks.chat.busy:
            self.panel.clear_transcript()
            self.panel.add("sys", "New chat. Ask me anything, or attach a file with 📎.")
        else:
            self.panel.add("sys", "— new conversation —")

    def history_menu(self, widget):
        from .chat_agent import chats_dir, recent_chats

        p = self.p
        m = tk.Menu(self.panel.win, tearoff=0, bg=p.surface, fg=p.fg, activebackground=p.accent,
                    activeforeground=p.on_accent)
        m.add_command(label="New chat", command=self.new_conversation)
        chats = recent_chats(15)
        if chats:
            m.add_separator()
            for cid, title in chats:
                when = f"{cid[6:8]}/{cid[4:6]} {cid[9:11]}:{cid[11:13]}"
                m.add_command(label=f"{when}   {title[:48]}", command=lambda c=cid: self.open_chat(c))
        m.add_separator()
        m.add_command(label="Open the chats folder", command=lambda: __import__("os").startfile(chats_dir()))
        m.tk_popup(widget.winfo_rootx(), widget.winfo_rooty() + widget.winfo_height())

    def open_chat(self, chat_id: str):
        chat = self.tasks.chat
        if chat.busy:
            self.notify("Wait for the current answer to finish first.")
            return
        try:
            data = chat.load(chat_id)
        except (OSError, ValueError, KeyError) as e:
            self.notify(f"Couldn't open that chat: {e}", error=True)
            return
        if self.settings.mode != "chat":
            self.set_mode("chat")
        self.panel.clear_transcript()
        self.panel.add("sys", f"Reopened: {data.get('title', 'chat')}. Attachments aren't kept, only their names.")
        for t in chat.turns:
            if t.role == "user":
                self.panel.add("you", t.text, files=t.files)
            else:
                self.panel.add("jarvis", t.text)
        self.show_panel(listen=False)

    def stream(self, task: Task, delta: str):
        """A piece of a chat reply (worker thread)."""
        self.post(self._stream, task.id, delta)

    def _stream(self, task_id: int, delta: str):
        if self.panel:
            if f"se{task_id}" not in self.panel.text.mark_names():
                self.panel.stream_begin(task_id)
            self.panel.stream_append(task_id, delta)

    def set_mode(self, mode: str):
        was = self.settings.mode
        self.settings.mode = mode
        self.settings.save()
        self.panel.refresh_footer()
        self.panel._refresh_placeholder()
        if mode == "chat" and was != "chat":
            self.panel.add("sys", "Chat mode: we just talk, I won't touch your PC. Attach files with 📎, paste "
                                  "a screenshot with Ctrl+V, or drop files here. Act mode does things on screen.")

    def refresh_local_models(self):
        """Fetch the local server's model list in the background, for the model menu."""
        def work():
            from .local_agent import list_local_models

            backend, url, _model = self.settings.local_target()
            try:
                self.local_models = list_local_models(backend, url, timeout=2.0)
            except Exception:
                pass

        threading.Thread(target=work, daemon=True).start()

    def set_local_model(self, model_id: str):
        s = self.settings
        if s.local_backend == "lmstudio":
            s.lmstudio_model = model_id
        elif s.local_backend == "fastflowlm":
            s.fastflowlm_model = model_id
        else:
            s.local_model = model_id
        self.set_model("local")

    def set_gemini(self, model_id: str):
        s = self.settings
        s.gemini_model, s.provider = model_id, "gemini"
        s.save()
        self.tasks.reset_clients()
        self.panel.refresh_footer()

    def set_model(self, model: str):
        if model == "local":
            self.settings.provider = "local"
            self.settings.save()
            self.tasks.reset_clients()
            self.panel.refresh_footer()
            return
        if self.settings.provider in ("local", "gemini"):
            self.settings.provider = "auto"
        self.tasks.claude_down_until = 0.0  # picking a Claude model means: try Claude again
        self.settings.model = model
        self.settings.validate()
        self.settings.save()
        self.tasks.reset_clients()
        self.panel.refresh_footer()

    # ------------------------------------------------------------------ settings, hotkey, tray
    def open_settings(self, welcome: bool = False, tab: str | None = None):
        SettingsWindow(self, welcome=welcome, tab=tab)

    def open_memory(self, tab: str = "Memory"):
        from .memory_ui import MemoryWindow

        MemoryWindow(self, tab=tab)

    def memory_command(self, text: str) -> bool:
        """Requests about Jarvis's memory and skills, handled right here. True if it was one."""
        from . import memory, skills

        sk = skills.command(text)
        mem = None if sk else memory.command(text)
        if not sk and not mem:
            return False
        tm = self.tasks
        if sk:
            op, name, rest = sk
            if op == "use":
                skill = tm.skills.find(name)
                if not skill:
                    self.panel.add("you", text)
                    self.notify(f"I don't have a skill called “{name}”. Say “what skills do you have?” to see them.")
                    return True
                return False if self._run_skill(text, skill, rest) else True
            self.panel.add("you", text)
            if op == "save":
                task = tm.last_finished()
                if not task:
                    self.notify("There's no finished task to save yet. Ask me to do something first, then say "
                                "“save that as a skill called …”.")
                    return True
                new = skills.from_task(name, task.text, task.trace)
                tm.skills.save(new)
                steps = sum(1 for ln in new.steps.splitlines() if ln[:1].isdigit())
                self.notify(f"📘 Saved the skill “{new.name}” ({steps} steps, from “{task.title}”). Say “{new.name}” "
                            "to use it. You can edit it under 🧠.")
            elif op == "list":
                names = [x.name for x in tm.skills.all()]
                self.notify("My skills: " + ", ".join(f"“{n}”" for n in names) + "." if names else
                            "I don't have any skills yet. After a task, say “save that as a skill called …”.")
            elif op == "delete":
                gone = tm.skills.delete(name)
                self.notify(f"Deleted the skill “{gone.name}”." if gone else f"I don't have a skill called “{name}”.")
            return True
        op, arg = mem
        self.panel.add("you", text)
        if op == "remember":
            if not self.settings.memory_on:
                self.notify("My memory is off. Turn it on under 🧠 first.")
            elif memory.is_secret(arg):
                self.notify("That looks like a password or code, so I won't keep it.")
            else:
                m = tm.memory.add(arg, "you")
                self.notify(f"🧠 I'll remember: {m.text}" if m else "I already have that.")
        elif op == "forget":
            gone = tm.memory.forget(arg)
            self.notify("🧠 Forgotten: " + "; ".join(m.text for m in gone) if gone else
                        f"I don't have a note about “{arg}”. Open 🧠 to see everything I remember.")
        else:
            n = len(tm.memory.items)
            self.notify(f"I have {n} note{'s' if n != 1 else ''}. Here they are; you can edit them." if n else
                        "I don't remember anything yet. Say “remember that …”, or let me learn as I work.")
            self.open_memory()
        return True

    def _run_skill(self, text: str, skill, rest: str) -> bool:
        if self.settings.mode == "chat":
            self.set_mode("act")
        result = self.tasks.submit(rest or skill.when, skill=skill)
        self.panel.add("you", text)
        if isinstance(result, str):
            self.notify(result)
            return False
        self.notify(f"📘 Using the skill “{skill.name}”.")
        self.esc.active.set()
        bring_to_front(self.prev_foreground)
        self.refresh()
        return False

    def settings_saved(self, before: dict, key_changed: bool):
        s = self.settings
        self.tasks.reset_clients()
        if key_changed or s.provider == "claude":
            self.tasks.claude_down_until = 0.0
        if s.whisper_model != before["whisper_model"]:
            self.voice = Voice(s.whisper_model)
            if s.voice:
                self.voice.preload()
        if s.hotkey != before["hotkey"]:
            self.register_hotkey()
        if s.start_with_windows != before["start_with_windows"]:
            threading.Thread(target=set_start_with_windows, args=(s.start_with_windows,), daemon=True).start()
        if s.screenshot_long_edge != self.screen.geometry.shot_width and s.screenshot_long_edge != max(
                self.screen.geometry.shot_width, self.screen.geometry.shot_height):
            self.screen = Screen(s.screenshot_long_edge)
            self.screen.before_grab = lambda: self._hide_from_capture(True)
            self.screen.after_grab = lambda: self._hide_from_capture(False)
            self.tasks.screen = self.screen
        if any(getattr(s, k) != before[k] for k in ("theme", "appearance", "avatar_size")):
            self.rebuild()
        else:
            self.panel.win.attributes("-alpha", s.opacity)
            self.apply_capture()
            self.refresh()
        self.panel.add("sys", "Settings saved.")

    def register_hotkey(self):
        if self.hotkey_thread:
            self.hotkey_thread.close()
        t = HotkeyThread(self.settings.hotkey, lambda: self.post(self.on_hotkey))
        t.start()
        t.ready.wait(2)
        self.hotkey_thread = t
        if t.error:
            self.post(self.panel.add, "sys", t.error)

    def _start_tray(self):
        try:
            import pystray
            from PIL import Image, ImageDraw
        except ImportError:
            return
        p = self.p
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.ellipse((4, 4, 60, 60), fill=p.bg if p.dark else "#0a0f1a", outline=p.accent, width=5)
        d.ellipse((22, 22, 42, 42), fill=p.accent2)
        menu = pystray.Menu(
            pystray.MenuItem(f"Ask {APP_NAME} ({self.settings.hotkey.title()})",
                             lambda: self.post(self.show_panel), default=True),
            pystray.MenuItem("Stop all tasks", lambda: self.post(self.stop_all)),
            pystray.MenuItem("New conversation", lambda: self.post(self.new_conversation)),
            pystray.MenuItem("Settings", lambda: self.post(self.open_settings)),
            pystray.MenuItem(f"Quit {APP_NAME}", lambda: self.post(self.quit)),
        )
        self.tray = pystray.Icon(APP_NAME, img, APP_NAME, menu)
        self.tray.run_detached()

    def quit(self):
        self.stop_all()
        self.esc.quit()
        if self.hotkey_thread:
            self.hotkey_thread.close()
        if self.tray:
            self.tray.stop()
        self.root.destroy()

    def run(self):
        self.root.after(30, self._pump)
        self.root.after(250, self._heartbeat)
        self.root.after(1000, self._repeat_tick)
        self.refresh_local_models()
        self.register_hotkey()
        self._start_tray()
        if self.settings.voice:
            self.voice.preload()
        name = self.settings.user_name.strip()
        hello = f"Good to see you{', ' + name if name else ''}. Press {self.settings.hotkey.title()} and talk, " \
                "or type below."
        self.panel.add("jarvis", hello)
        if not get_api_key() and not self.settings.demo and self.settings.provider == "claude":
            self.open_settings(welcome=True)
        else:
            self.show_panel(listen=False)
        self.root.mainloop()
