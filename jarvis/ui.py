"""The app: avatar, panel, pointer overlay, tray, hotkey, voice and the task manager wired together."""
from __future__ import annotations

import queue
import sys
import threading
import time
import tkinter as tk

from . import APP_NAME
from .avatar import Avatar, Bubble
from .repeat import Repeater, is_stop_command, parse as parse_repeat
from .config import MODELS, Settings, get_api_key
from .desktop import Desktop, bring_to_front, foreground_window
from .hotkeys import EscWatcher, HotkeyThread
from .screen import Screen, exclude_from_capture
from .settings_ui import SettingsWindow, set_start_with_windows
from .speech import Speaker
from .tasks import STOP_WORDS, Task, TaskManager
from .theme import BODY_FONT, HUD_FONT, SMALL_FONT, Palette, blend, palette
from .voice import Voice, VoiceUnavailable

KEY = "#010203"
GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WS_EX_APPWINDOW = 0x00040000
PLACEHOLDER = "Ask Jarvis…   (one request per line runs them in parallel)"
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


def ex_style(hwnd: int, add: int = 0, remove: int = 0) -> None:
    if sys.platform != "win32" or not hwnd:
        return
    import ctypes

    u = ctypes.windll.user32
    get = getattr(u, "GetWindowLongPtrW", u.GetWindowLongW)
    put = getattr(u, "SetWindowLongPtrW", u.SetWindowLongW)
    put(hwnd, GWL_EXSTYLE, (get(hwnd, GWL_EXSTYLE) | add) & ~remove)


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


class Panel:
    """The chat panel: header, transcript, task list, confirm card, input and footer."""

    def __init__(self, app):
        self.app = app
        p = self.p = app.p
        s = app.settings
        self.expanded = s.panel_expanded
        w = self.win = tk.Toplevel(app.root)
        w.overrideredirect(True)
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
        for glyph, cmd in (("⚙", app.open_settings), ("—", app.minimize), ("✕", app.minimize)):
            self._icon(btns, glyph, cmd)
        btns.winfo_children()[0].pack_configure()
        for wdg in (h, titles, logo, *titles.winfo_children()):
            wdg.bind("<ButtonPress-1>", self._drag_start, add="+")
            wdg.bind("<B1-Motion>", self._drag_move, add="+")
            wdg.bind("<ButtonRelease-1>", lambda _e: app.save_panel_position(), add="+")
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
        self.entry.pack(side="left", fill="both", expand=True)
        self.entry.bind("<Return>", self._enter)
        self.entry.bind("<Shift-Return>", lambda _e: None)
        self.entry.bind("<KeyRelease>", lambda _e: self._autosize())
        self.entry.bind("<Key>", self._key, add="+")
        self.entry.bind("<Escape>", lambda _e: app.minimize())
        self.entry.bind("<FocusIn>", lambda _e: self._placeholder(False))
        self.entry.bind("<FocusOut>", lambda _e: self._placeholder(True))
        self._ph = False
        self._placeholder(True)

        # footer
        f = tk.Frame(w, bg=p.bg)
        f.pack(fill="x", padx=14, pady=(0, 12))
        self.mode_chips = {}
        for mode, label in (("act", "Act"), ("confirm", "Confirm"), ("point", "Point")):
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

        # Resize handles on the edges and corners (the window has no OS frame). Made last so they sit on top.
        self.grips: list[tk.Frame] = []
        g = app.px(6)
        c = app.px(14)
        specs = [
            ("n", "size_ns", dict(relx=0, rely=0, relwidth=1, height=g)),
            ("s", "size_ns", dict(relx=0, rely=1, y=-g, relwidth=1, height=g)),
            ("w", "size_we", dict(relx=0, rely=0, width=g, relheight=1)),
            ("e", "size_we", dict(relx=1, x=-g, rely=0, width=g, relheight=1)),
            ("nw", "size_nw_se", dict(relx=0, rely=0, width=c, height=c)),
            ("se", "size_nw_se", dict(relx=1, rely=1, x=-c, y=-c, width=c, height=c)),
            ("ne", "size_ne_sw", dict(relx=1, rely=0, x=-c, width=c, height=c)),
            ("sw", "size_ne_sw", dict(relx=0, rely=1, y=-c, width=c, height=c)),
        ]
        for side, cursor, place in specs:
            grip = tk.Frame(w, bg=p.bg, cursor=cursor,
                            highlightthickness=0)
            grip.place_info_spec = place
            grip.bind("<ButtonPress-1>", lambda e, sd=side: self._resize_start(e, sd))
            grip.bind("<B1-Motion>", self._resize_move)
            grip.bind("<ButtonRelease-1>", lambda _e: self._resize_end())
            self.grips.append(grip)
        # a small visible handle in the bottom-right corner
        self.corner = tk.Label(w, text="◢", bg=p.bg, fg=p.muted, font=("Segoe UI Symbol", 8), cursor="size_nw_se")
        self.corner.bind("<ButtonPress-1>", lambda e: self._resize_start(e, "se"))
        self.corner.bind("<B1-Motion>", self._resize_move)
        self.corner.bind("<ButtonRelease-1>", lambda _e: self._resize_end())

        self.hwnd = hwnd_of(w)
        ex_style(self.hwnd, add=WS_EX_TOOLWINDOW, remove=WS_EX_APPWINDOW)
        dwm_chrome(self.hwnd, p.dark)
        self.apply_size()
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
        if text:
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
        return PLACEHOLDER

    def _refresh_placeholder(self):
        if self._ph:
            self.entry.delete("1.0", "end")
            self.entry.insert("1.0", self._placeholder_text())

    def render_steer(self, running: list[Task]):
        """The 'Send to' chips and the Stop button, shown only while something runs."""
        p, bar = self.p, self.steer_bar
        ids = [t.id for t in running]
        before = self.target
        if self._target_auto or (self.target is not None and self.target not in ids):
            self.target = ids[0] if len(ids) == 1 else None
            self._target_auto = True
        if self.target != before:
            self._refresh_placeholder()  # keep the hint in the box in step with where text goes
        for child in bar.winfo_children():
            child.destroy()
        if not running:
            bar.pack_forget()
            return
        if not bar.winfo_ismapped():
            bar.pack(fill="x", padx=14, pady=(8, 0), before=self.input_box)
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
        where = "LM Studio" if backend == "lmstudio" else "Ollama"
        models = [x for x in self.app.local_models if x.get("vision") is not False] or [{"id": local_model}]
        cur_local = f"local:{local_model}" if s.provider == "local" else current
        var = tk.StringVar(value=cur_local)
        for x in models:
            m.add_radiobutton(label=f"Local · {x['id']}  ({where}, free)", value=f"local:{x['id']}", variable=var,
                              command=lambda i=x["id"]: self.app.set_local_model(i))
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
        if self.app.tasks.use_local():
            name = s.local_target()[2].split("/")[-1].split(":")[0]
            self.model_lbl.configure(text=f"Local · {name} ▾")
        else:
            self.model_lbl.configure(text=f"{SHORT_MODEL.get(s.model, s.model)}{fast} ▾")

    # ------------------------------------------------------------------ layout
    MIN_W, MIN_H = 480, 400  # smallest expanded size, before DPI scaling

    def apply_size(self):
        self.text.configure(height=16 if self.expanded else 6)
        self.expand_btn.configure(text="⤡" if self.expanded else "⤢")
        self.win.update_idletasks()
        size = self.app.settings.panel_size
        if self.expanded and size:
            # A fixed size: let the transcript take whatever room is left, so the input never gets cut off.
            self.text.configure(height=3)
            left, top, vw, vh = virtual_screen()
            width = max(self.app.px(self.MIN_W), min(size[0], vw))
            height = max(self.app.px(self.MIN_H), min(size[1], vh))
            self.win.geometry(f"{width}x{height}")
        else:
            width = self.app.px(640 if self.expanded else 470)
            self.win.geometry(f"{width}x{self.win.winfo_reqheight()}")
        self.confirm_text.configure(wraplength=width - 60)
        self._show_grips(self.expanded)

    def _show_grips(self, on: bool):
        for grip in self.grips:
            if on:
                grip.place(**grip.place_info_spec)
                grip.lift()
            else:
                grip.place_forget()
        if on:
            self.corner.place(relx=1, rely=1, x=-self.app.px(16), y=-self.app.px(16))
            self.corner.lift()
        else:
            self.corner.place_forget()

    def _resize_start(self, e, side: str):
        w = self.win
        self._resize = (side, e.x_root, e.y_root, w.winfo_x(), w.winfo_y(), w.winfo_width(), w.winfo_height())

    def _resize_move(self, e):
        if not getattr(self, "_resize", None):
            return
        side, x0, y0, wx, wy, ww, wh = self._resize
        dx, dy = e.x_root - x0, e.y_root - y0
        min_w, min_h = self.app.px(self.MIN_W), self.app.px(self.MIN_H)
        x, y, width, height = wx, wy, ww, wh
        if "e" in side:
            width = max(min_w, ww + dx)
        if "s" in side:
            height = max(min_h, wh + dy)
        if "w" in side:
            width = max(min_w, ww - dx)
            x = wx + ww - width
        if "n" in side:
            height = max(min_h, wh - dy)
            y = wy + wh - height
        self.text.configure(height=3)  # the transcript fills the rest, so the input never gets cut off
        self.win.geometry(f"{width}x{height}+{x}+{y}")
        self.confirm_text.configure(wraplength=width - 60)
        self.app.panel_moved = True

    def _resize_end(self):
        if not getattr(self, "_resize", None):
            return
        self._resize = None
        s = self.app.settings
        s.panel_size = [self.win.winfo_width(), self.win.winfo_height()]
        s.save()
        self.app.save_panel_position()

    def toggle_expand(self):
        self.expanded = not self.expanded
        self.app.settings.panel_expanded = self.expanded
        self.app.settings.save()
        self.apply_size()
        self.app.place_panel()

    def _drag_start(self, e):
        self._drag = (e.x_root - self.win.winfo_x(), e.y_root - self.win.winfo_y())

    def _drag_move(self, e):
        dx, dy = getattr(self, "_drag", (0, 0))
        self.win.geometry(f"+{e.x_root - dx}+{e.y_root - dy}")
        self.app.panel_moved = True

    # ------------------------------------------------------------------ content
    def add(self, who: str, text: str, tag: str | None = None):
        t = self.text
        t.configure(state="normal")
        if who == "you":
            t.insert("end", "\nYOU\n", "you_l")
            t.insert("end", text + "\n", "you")
        elif who == "jarvis":
            t.insert("end", "\nJARVIS\n" if not tag else f"\nJARVIS · {tag}\n", "j_l")
            t.insert("end", text + "\n", "j")
        elif who == "error":
            t.insert("end", "\nJARVIS\n" if not tag else f"\nJARVIS · {tag}\n", "j_l")
            t.insert("end", text + "\n", "err")
        else:
            t.insert("end", text + "\n", "sys")
        # keep the transcript bounded
        if int(t.index("end-1c").split(".")[0]) > 400:
            t.delete("1.0", "100.0")
        t.see("end")
        t.configure(state="disabled")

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
        p = self.p
        for child in self.tasks_frame.winfo_children():
            child.destroy()
        shown = [t for t in tasks if t.status == "running"]
        if self.expanded:
            shown += [t for t in tasks if t.status != "running"][: max(0, 6 - len(shown))]
        repeats = self.app.repeater.active()
        if not shown and not repeats:
            return
        tk.Label(self.tasks_frame, text="TASKS", bg=p.bg, fg=p.accent, font=("Bahnschrift", 9)).pack(
            anchor="w", pady=(8, 2))
        for r in repeats:
            row = tk.Frame(self.tasks_frame, bg=p.surface)
            row.pack(fill="x", pady=2)
            tk.Label(row, text="↻", bg=p.surface, fg=p.accent2, font=("Segoe UI Symbol", 11), width=2).pack(
                side="left", padx=(6, 0))
            info = tk.Frame(row, bg=p.surface)
            info.pack(side="left", fill="x", expand=True, pady=3)
            title = r.text if len(r.text) <= 48 else r.text[:47] + "…"
            tk.Label(info, text=title, bg=p.surface, fg=p.fg, font=("Segoe UI", 10), anchor="w").pack(fill="x")
            tk.Label(info, text=r.status(self.app.repeater.running(r))[:90], bg=p.surface, fg=p.muted,
                     font=SMALL_FONT, anchor="w").pack(fill="x")
            x = tk.Label(row, text="■", bg=p.surface, fg=p.muted, font=("Segoe UI Symbol", 10), cursor="hand2", padx=8)
            x.pack(side="right")
            x.bind("<Button-1>", lambda _e, i=r.id: (self.app.repeater.stop(i), self.app.refresh()))
        spin = "◐◓◑◒"[int(time.monotonic() * 4) % 4]
        for t in sorted(shown, key=lambda x: x.id):
            row = tk.Frame(self.tasks_frame, bg=p.surface)
            row.pack(fill="x", pady=2)
            icon, col = {"running": (spin, p.accent), "done": ("✓", p.ok), "failed": ("!", p.danger),
                         "stopped": ("■", p.muted)}[t.status]
            tk.Label(row, text=icon, bg=p.surface, fg=col, font=("Segoe UI Symbol", 11), width=2).pack(side="left",
                                                                                                    padx=(6, 0))
            info = tk.Frame(row, bg=p.surface)
            info.pack(side="left", fill="x", expand=True, pady=3)
            tk.Label(info, text=f"#{t.id}  {t.title}", bg=p.surface, fg=p.fg, font=("Segoe UI", 10),
                     anchor="w").pack(fill="x")
            sub = t.progress if t.status == "running" else (t.reply[:80] if t.reply else t.status)
            if sub:
                tk.Label(info, text=sub[:90], bg=p.surface, fg=p.muted, font=SMALL_FONT, anchor="w").pack(fill="x")
            if t.status == "running":
                x = tk.Label(row, text="■", bg=p.surface, fg=p.danger, font=("Segoe UI Symbol", 10), cursor="hand2",
                             padx=8)
                x.pack(side="right")
                x.bind("<Button-1>", lambda _e, i=t.id: self.app.tasks.stop(i))
                st = tk.Label(row, text="✎", bg=p.surface, fg=p.accent, font=("Segoe UI Symbol", 10), cursor="hand2",
                              padx=4)
                st.pack(side="right")
                st.bind("<Button-1>", lambda _e, i=t.id: (self.set_target(i), self.entry.focus_set()))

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
        # Tk is DPI aware here, so sizes are physical pixels: scale our layout with the display.
        self.dpi = max(1.0, self.root.winfo_fpixels("1i") / 96)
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
        """Around Jarvis's own screenshots: hide its windows even when they're shown in screen shares."""
        if not self.settings.show_in_screen_share:
            return
        for h in self.our_hwnds():
            exclude_from_capture(h, hide)
        if hide:
            time.sleep(0.05)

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
        time.sleep(0.18 if self.settings.mode != "point" else 0.05)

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
        prefix = f"#{task_id} " if self.tasks.running_count() > 1 else ""
        self.panel.add_note(kind, text, prefix)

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
            text = f"Working on: {t.title}\n{t.progress}\nTo steer it, click the mic and say what to change."
        else:
            lines = [f"#{t.id} {t.title[:30]}: {t.detail[:40] or 'starting'} ({t.elapsed}s)" for t in running[:4]]
            text = f"{len(running)} tasks running\n" + "\n".join(lines)
        if text != getattr(self, "_last_progress", ""):
            self._last_progress = text
            self.say_in_bubble(text, ms=0, on_stop=self.stop_all)

    def _task_done(self, task: Task):
        tag = f"#{task.id}" if len(self.tasks.tasks) > 1 else None
        if task.status == "failed":
            self.panel.add("error", task.reply, tag)
            self.avatar.alert()
        else:
            self.panel.add("jarvis", task.reply, tag)
        if task.status != "stopped":
            text = f"{tag}  {task.reply}" if tag else task.reply
            ms = min(20000, 6000 + 60 * len(task.reply))
            self._last_progress = ""
            self._hold_bubble_until = time.monotonic() + ms / 1000
            self.say_in_bubble(text, error=task.status == "failed", ms=ms)
        if task.status != "stopped":
            prefix = f"Task {task.id}. " if self.tasks.running_count() or len(self.tasks.running()) else ""
            self.speaker.say(prefix + task.reply)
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
        s, g = self.settings, self.screen.geometry
        pw = self.panel.win
        pw.update_idletasks()
        w, h = pw.winfo_reqwidth(), pw.winfo_reqheight()
        ax, ay = self.avatar.win.winfo_x(), self.avatar.win.winfo_y()
        aw = self.avatar.w
        x = ax - w - 8 if ax - w - 8 > g.left else ax + aw + 8
        y = min(max(g.top + 10, ay + aw - h), g.top + g.height - h - self.px(56))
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
        if not lines:
            return
        self.stop_listening(keep=False)
        said = " ".join(text.lower().split()).strip(" .!")
        if said in STOP_WORDS and (self.tasks.running() or self.repeater.active()):
            self.panel.clear_text()
            self.panel.add("you", text.strip())
            self.stop_all()
            self.notify("Stopped.")
            return
        if target is not None and self.tasks.steer(target, text.strip()):
            self.panel.clear_text()
            self.panel.add("you", f"✎ #{target}  {text.strip()}")
            self.say_in_bubble(f"Got it, I'll use that at the next step:\n“{text.strip()}”", ms=5000)
            self.refresh()
            return
        if len(lines) == 1 and lines[0].lower() in ("new", "start over", "reset", "new chat"):
            self.new_conversation()
            self.panel.clear_text()
            return
        if not get_api_key() and not self.settings.demo and self.settings.provider == "claude":
            self.notify("Add an Anthropic API key first (Settings > AI), or turn on Demo mode.", error=True)
            self.open_settings(tab="AI")
            return
        self.panel.clear_text()
        started = 0
        for i, line in enumerate(lines):
            if is_stop_command(line):
                n = self.repeater.stop_all()
                self.panel.add("you", line)
                self.notify(f"Stopped repeating ({n} repeat{'s' if n != 1 else ''})." if n else "Nothing is repeating.")
                continue
            rep = parse_repeat(line)
            if rep:
                task_text, interval, count = rep
                if not self.tasks.running():
                    self.desktop.stop_all.clear()  # an earlier Esc-twice mustn't cancel this new repeat
                job = self.repeater.add(task_text, interval, count)
                self.panel.add("you", line)
                self.notify(f"Okay, I'll do “{task_text}” {job.describe()}. Say “stop repeating”, press ■, "
                            "or press Esc twice to stop.")
                started += 1
                continue
            result = self.tasks.submit(line, fresh=i > 0)
            if isinstance(result, str):
                self.notify(result)
                break
            started += 1
            self.panel.add("you", line if len(lines) == 1 and len(self.tasks.tasks) <= 1 else f"#{result.id}  {line}")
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
        self.panel.add("sys", "— new conversation —")

    def set_mode(self, mode: str):
        self.settings.mode = mode
        self.settings.save()
        self.panel.refresh_footer()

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
        else:
            s.local_model = model_id
        self.set_model("local")

    def set_model(self, model: str):
        if model == "local":
            self.settings.provider = "local"
            self.settings.save()
            self.tasks.reset_clients()
            self.panel.refresh_footer()
            return
        if self.settings.provider == "local":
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
