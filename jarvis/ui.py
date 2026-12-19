"""The floating bar, the pointer overlay, the settings window and the tray icon (tkinter + pystray)."""
from __future__ import annotations

import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk

from . import APP_NAME, __version__
from .agent import Agent
from .config import EFFORTS, MODES, Settings, get_api_key, set_api_key
from .hotkeys import EscWatcher, HotkeyThread
from .screen import Screen, exclude_from_capture
from .speech import Speaker
from .voice import Voice, VoiceUnavailable

BG = "#15171c"
FG = "#e8eaf0"
MUTED = "#8b91a1"
ACCENT = "#4f8cff"
RED = "#ff5a5f"
KEY = "#010203"  # transparent colour for the overlay

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WS_EX_APPWINDOW = 0x00040000


def _hwnd(win: tk.Misc) -> int:
    if sys.platform != "win32":
        return 0
    import ctypes

    win.update_idletasks()
    return ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()


def _ex_style(hwnd: int, add: int = 0, remove: int = 0) -> None:
    if sys.platform != "win32" or not hwnd:
        return
    import ctypes

    u = ctypes.windll.user32
    get = getattr(u, "GetWindowLongPtrW", u.GetWindowLongW)
    put = getattr(u, "SetWindowLongPtrW", u.SetWindowLongW)
    style = get(hwnd, GWL_EXSTYLE)
    put(hwnd, GWL_EXSTYLE, (style | add) & ~remove)


def _foreground() -> int:
    if sys.platform != "win32":
        return 0
    import ctypes

    return ctypes.windll.user32.GetForegroundWindow()


def _set_foreground(hwnd: int) -> None:
    if sys.platform == "win32" and hwnd:
        import ctypes

        ctypes.windll.user32.SetForegroundWindow(hwnd)


class Overlay:
    """A click-through, capture-excluded layer that shows where Jarvis is about to act."""

    def __init__(self, root: tk.Tk, geometry):
        self.g = geometry
        self.win = tk.Toplevel(root)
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
        h = _hwnd(self.win)
        _ex_style(h, add=WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
        exclude_from_capture(h)
        self._clear_job = None
        self.win.withdraw()

    def point(self, x: int, y: int, label: str, hold_ms: int = 1400):
        x -= self.g.left
        y -= self.g.top
        c = self.canvas
        c.delete("all")
        r = 22
        c.create_oval(x - r, y - r, x + r, y + r, outline=ACCENT, width=4)
        c.create_oval(x - 5, y - 5, x + 5, y + 5, fill=ACCENT, outline="")
        if label:
            tx, ty = x + r + 10, y - r
            t = c.create_text(tx + 10, ty + 12, text=label, fill="white", anchor="w", font=("Segoe UI", 11, "bold"))
            x0, y0, x1, y1 = c.bbox(t)
            bg = c.create_rectangle(x0 - 10, y0 - 5, x1 + 10, y1 + 5, fill=ACCENT, outline="")
            c.tag_lower(bg, t)
        self.win.deiconify()
        self.win.attributes("-topmost", True)
        if self._clear_job:
            self.win.after_cancel(self._clear_job)
        self._clear_job = self.win.after(hold_ms, self.clear)

    def clear(self):
        self.canvas.delete("all")
        self.win.withdraw()


class SettingsWindow:
    def __init__(self, app: "JarvisApp", welcome: bool = False):
        self.app = app
        s = app.settings
        w = self.win = tk.Toplevel(app.root)
        w.title(f"{APP_NAME} settings")
        w.attributes("-topmost", True)
        w.resizable(False, False)
        frm = ttk.Frame(w, padding=16)
        frm.grid(sticky="nsew")
        row = 0
        if welcome:
            ttk.Label(frm, text=f"Welcome to {APP_NAME}. Paste an Anthropic API key to start, or tick Demo to try it "
                      "without one.", wraplength=420).grid(row=row, column=0, columnspan=2, sticky="w", pady=(0, 10))
            row += 1
        ttk.Label(frm, text="Anthropic API key").grid(row=row, column=0, sticky="w")
        have = bool(get_api_key())
        self.key = tk.StringVar()
        e = ttk.Entry(frm, textvariable=self.key, show="•", width=42)
        e.grid(row=row, column=1, sticky="we", pady=3)
        row += 1
        ttk.Label(frm, text=("A key is saved in Windows Credential Manager. Leave blank to keep it."
                             if have else "Get one at console.anthropic.com. It's saved in Windows Credential Manager."),
                  foreground="#666", wraplength=330).grid(row=row, column=1, sticky="w")
        row += 1

        self.model = tk.StringVar(value=s.model)
        self.effort = tk.StringVar(value=s.effort)
        self.mode = tk.StringVar(value=s.mode)
        self.hotkey = tk.StringVar(value=s.hotkey)
        self.whisper = tk.StringVar(value=s.whisper_model)
        self.voice = tk.BooleanVar(value=s.voice)
        self.speak = tk.BooleanVar(value=s.speak_replies)
        self.fast = tk.BooleanVar(value=s.fast_mode)
        self.demo = tk.BooleanVar(value=s.demo)

        def add(label, widget):
            nonlocal row
            ttk.Label(frm, text=label).grid(row=row, column=0, sticky="w")
            widget.grid(row=row, column=1, sticky="we", pady=3)
            row += 1

        add("Model", ttk.Combobox(frm, textvariable=self.model,
                                  values=["claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5-2"]))
        add("Effort", ttk.Combobox(frm, textvariable=self.effort, values=list(EFFORTS), state="readonly"))
        add("Mode", ttk.Combobox(frm, textvariable=self.mode, values=list(MODES), state="readonly"))
        ttk.Label(frm, text="act: does it.  confirm: asks before each set of clicks or typing.  point: only shows "
                  "you where, never clicks.", foreground="#666", wraplength=330).grid(row=row, column=1, sticky="w")
        row += 1
        add("Shortcut", ttk.Entry(frm, textvariable=self.hotkey))
        add("Speech model", ttk.Combobox(frm, textvariable=self.whisper,
                                         values=["tiny.en", "base.en", "small.en", "small", "medium"]))
        for text, var in (("Talk to it (microphone, transcribed on this PC)", self.voice),
                          ("Read replies aloud", self.speak),
                          ("Fast mode (Opus 5.5 only, twice the price)", self.fast),
                          ("Demo (no key, nothing is sent anywhere)", self.demo)):
            ttk.Checkbutton(frm, text=text, variable=var).grid(row=row, column=1, sticky="w")
            row += 1
        ttk.Label(frm, text="What leaves this PC: your request and screenshots of your main screen go to Anthropic "
                  "while a request runs. Your voice is transcribed here and never sent.", foreground="#666",
                  wraplength=420).grid(row=row, column=0, columnspan=2, sticky="w", pady=(10, 0))
        row += 1
        btns = ttk.Frame(frm)
        btns.grid(row=row, column=0, columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(btns, text="Cancel", command=w.destroy).pack(side="right", padx=4)
        ttk.Button(btns, text="Save", command=self.save).pack(side="right")
        ttk.Label(frm, text=f"{APP_NAME} {__version__}", foreground="#999").grid(row=row, column=0, sticky="w")
        w.bind("<Return>", lambda _e: self.save())
        w.bind("<Escape>", lambda _e: w.destroy())
        e.focus_set()

    def save(self):
        app = self.app
        s = app.settings
        if self.key.get().strip():
            set_api_key(self.key.get().strip())
        old_hotkey, old_whisper = s.hotkey, s.whisper_model
        s.model = self.model.get().strip() or s.model
        s.effort, s.mode = self.effort.get(), self.mode.get()
        s.hotkey = self.hotkey.get().strip().lower() or s.hotkey
        s.whisper_model = self.whisper.get().strip() or s.whisper_model
        s.voice, s.speak_replies = self.voice.get(), self.speak.get()
        s.fast_mode, s.demo = self.fast.get(), self.demo.get()
        s.validate()
        s.save()
        app.agent.reset_client()
        app.agent.new_conversation()
        if s.whisper_model != old_whisper:
            app.voice = Voice(s.whisper_model)
            if s.voice:
                app.voice.preload()
        if s.hotkey != old_hotkey:
            app.register_hotkey()
        self.win.destroy()
        app.set_reply(f"Saved. Press {s.hotkey.title()} and talk.")


class JarvisApp:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.q: queue.Queue = queue.Queue()
        self.root = tk.Tk()
        self.root.withdraw()
        self.screen = Screen(settings.screenshot_long_edge)
        self.agent = Agent(settings, self.screen, ui=self)
        self.voice = Voice(settings.whisper_model)
        self.speaker = Speaker()
        self.busy = False
        self.listening = False
        self.rec_stop = threading.Event()
        self.prev_foreground = 0
        self._confirm_wait: tuple[threading.Event, list] | None = None
        self.esc = EscWatcher(self.agent.stop, self.agent.executor.injecting)
        self.esc.start()
        self.hotkey_thread: HotkeyThread | None = None
        self._build_bar()
        self.overlay = Overlay(self.root, self.screen.geometry)
        self.tray = None

    # ------------------------------------------------------------ thread-safe plumbing
    def post(self, fn, *args):
        self.q.put((fn, args))

    def _pump(self):
        try:
            while True:
                fn, args = self.q.get_nowait()
                try:
                    fn(*args)
                except Exception as e:  # keep the UI alive
                    import traceback

                    traceback.print_exc()
                    self.set_reply(f"Something went wrong: {e}")
        except queue.Empty:
            pass
        self.root.after(30, self._pump)

    # Agent UI protocol (called from the worker thread)
    def status(self, text: str) -> None:
        self.post(self.set_status, text)

    def point(self, x: int, y: int, label: str) -> None:
        hold = 6000 if self.settings.mode == "point" else 1200
        self.post(self.overlay.point, x, y, label, hold)
        time.sleep(0.18 if self.settings.mode != "point" else 0.05)

    def confirm(self, summary: str) -> bool:
        ev, box = threading.Event(), [False]
        self._confirm_wait = (ev, box)
        self.post(self._show_confirm, summary)
        while not ev.wait(0.1):
            if self.agent.stop.is_set():
                return False
        return box[0]

    # ------------------------------------------------------------ the bar
    def _build_bar(self):
        b = self.bar = tk.Toplevel(self.root)
        b.overrideredirect(True)
        b.attributes("-topmost", True)
        b.attributes("-alpha", 0.97)
        b.configure(bg=BG, padx=12, pady=10)
        top = tk.Frame(b, bg=BG)
        top.pack(fill="x")
        self.dot = tk.Canvas(top, width=22, height=22, bg=BG, highlightthickness=0)
        self.dot.pack(side="left", padx=(0, 8))
        self._dot = self.dot.create_oval(4, 4, 18, 18, fill=MUTED, outline="")
        self.dot.bind("<Button-1>", lambda _e: self.toggle_listen())
        self.entry = tk.Entry(top, bg="#20232a", fg=FG, insertbackground=FG, relief="flat",
                              font=("Segoe UI", 12), width=46)
        self.entry.pack(side="left", fill="x", expand=True, ipady=6)
        self.entry.bind("<Return>", lambda _e: self.submit(self.entry.get()))
        self.entry.bind("<Escape>", lambda _e: self.hide())
        self.entry.bind("<Key>", lambda _e: self.stop_listening() if self.listening else None)
        for text, cmd in (("⚙", self.open_settings), ("✕", self.hide)):
            lbl = tk.Label(top, text=text, bg=BG, fg=MUTED, font=("Segoe UI", 12), cursor="hand2")
            lbl.pack(side="left", padx=(8, 0))
            lbl.bind("<Button-1>", lambda _e, c=cmd: c())
        self.status_var = tk.StringVar(value="")
        self.reply_var = tk.StringVar(value="")
        self.status_lbl = tk.Label(b, textvariable=self.status_var, bg=BG, fg=MUTED, anchor="w",
                                   font=("Segoe UI", 9), wraplength=520, justify="left")
        self.status_lbl.pack(fill="x", pady=(6, 0))
        self.reply_lbl = tk.Label(b, textvariable=self.reply_var, bg=BG, fg=FG, anchor="w",
                                  font=("Segoe UI", 11), wraplength=520, justify="left")
        self.reply_lbl.pack(fill="x")
        self.confirm_row = tk.Frame(b, bg=BG)
        self.allow_btn = tk.Button(self.confirm_row, text="Allow (Enter)", bg=ACCENT, fg="white", relief="flat",
                                   command=lambda: self._answer_confirm(True))
        self.deny_btn = tk.Button(self.confirm_row, text="Don't", bg="#2a2d35", fg=FG, relief="flat",
                                  command=lambda: self._answer_confirm(False))
        self.allow_btn.pack(side="left")
        self.deny_btn.pack(side="left", padx=8)
        for w in (b, top, self.status_lbl, self.reply_lbl):
            w.bind("<ButtonPress-1>", self._drag_start, add="+")
            w.bind("<B1-Motion>", self._drag_move, add="+")
        b.update_idletasks()
        self.bar_hwnd = _hwnd(b)
        _ex_style(self.bar_hwnd, add=WS_EX_TOOLWINDOW, remove=WS_EX_APPWINDOW)
        exclude_from_capture(self.bar_hwnd)
        g = self.screen.geometry
        b.update_idletasks()
        bw = max(b.winfo_reqwidth(), 560)
        x = g.left + (g.width - bw) // 2
        y = g.top + int(g.height * 0.78)
        b.geometry(f"+{x}+{y}")
        b.withdraw()
        self.visible = False

    def _drag_start(self, e):
        self._drag = (e.x_root - self.bar.winfo_x(), e.y_root - self.bar.winfo_y())

    def _drag_move(self, e):
        dx, dy = getattr(self, "_drag", (0, 0))
        self.bar.geometry(f"+{e.x_root - dx}+{e.y_root - dy}")

    def set_status(self, text: str):
        self.status_var.set(text)

    def set_reply(self, text: str):
        self.reply_var.set(text)

    def set_dot(self, color: str):
        self.dot.itemconfigure(self._dot, fill=color)

    def show(self, listen: bool | None = None):
        if not self.visible:
            fg = _foreground()
            if fg and fg != self.bar_hwnd:
                self.prev_foreground = fg
        self.bar.deiconify()
        self.bar.attributes("-topmost", True)
        self.bar.lift()
        self.bar.focus_force()
        self.entry.focus_set()
        self.visible = True
        if listen is None:
            listen = self.settings.voice
        if listen and not self.busy and not self.listening:
            self.start_listening()

    def hide(self):
        self.stop_listening()
        self.bar.withdraw()
        self.visible = False
        self.speaker.stop()

    def on_hotkey(self):
        if self.busy:
            self.show(listen=False)
        elif self.listening:
            self.stop_listening()
        elif self.visible and not self.entry.get().strip():
            self.hide()
        else:
            self.show()

    # ------------------------------------------------------------ voice
    def toggle_listen(self):
        if self.listening:
            self.stop_listening()
        elif not self.busy:
            self.start_listening()

    def start_listening(self):
        if self.voice.error:
            self.set_status(self.voice.error)
            return
        self.speaker.stop()
        self.listening = True
        self.rec_stop.clear()
        self.set_dot(RED)
        self.set_status("Listening... (type instead, or press the shortcut again when you're done)")
        threading.Thread(target=self._listen_worker, daemon=True).start()

    def stop_listening(self):
        self.rec_stop.set()

    def _listen_worker(self):
        try:
            audio = self.voice.record(self.rec_stop, on_level=lambda lvl: self.post(self._level, lvl))
            typed = self.rec_stop.is_set() and bool(self.entry.get().strip())
            if typed:
                self.post(self._listen_done, "", "")
                return
            self.post(self.set_status, "Transcribing...")
            text = self.voice.transcribe(audio)
            self.post(self._listen_done, text, "" if text else "I didn't catch that. Try again or type it.")
        except VoiceUnavailable as e:
            self.voice.error = str(e)
            self.post(self._listen_done, "", str(e))
        except Exception as e:
            self.post(self._listen_done, "", f"Voice error: {e}")

    def _level(self, lvl: float):
        if self.listening:
            r = 4 + min(6, int(lvl * 120))
            self.dot.coords(self._dot, 11 - r, 11 - r, 11 + r, 11 + r)

    def _listen_done(self, text: str, message: str):
        self.listening = False
        self.dot.coords(self._dot, 4, 4, 18, 18)
        self.set_dot(MUTED)
        if message:
            self.set_status(message)
        elif not text:
            self.set_status("")
        if text:
            self.entry.delete(0, "end")
            self.entry.insert(0, text)
            self.submit(text)

    # ------------------------------------------------------------ running a request
    def submit(self, text: str):
        text = text.strip()
        if not text or self.busy:
            return
        self.stop_listening()
        if text.lower() in ("new", "start over", "reset"):
            self.agent.new_conversation()
            self.entry.delete(0, "end")
            self.set_reply("Starting fresh.")
            return
        self.busy = True
        self.set_dot(ACCENT)
        self.set_reply("")
        self.set_status("Working... press Esc twice to stop.")
        # Hand the keyboard back to the app the person was using, and let clicks pass through the bar.
        _set_foreground(self.prev_foreground)
        _ex_style(self.bar_hwnd, add=WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE)
        self.esc.active.set()
        threading.Thread(target=self._run_worker, args=(text,), daemon=True).start()

    def _run_worker(self, text: str):
        try:
            result = self.agent.run(text)
            reply, ok = result.text, result.ok
        except Exception as e:
            import traceback

            traceback.print_exc()
            reply, ok = _friendly_error(e), False
        self.post(self._run_done, reply, ok)

    def _run_done(self, reply: str, ok: bool):
        self.busy = False
        self.esc.active.clear()
        _ex_style(self.bar_hwnd, remove=WS_EX_TRANSPARENT | WS_EX_NOACTIVATE)
        self.confirm_row.pack_forget()
        self.set_dot(MUTED)
        self.set_status("")
        self.set_reply(reply)
        self.entry.delete(0, "end")
        if not self.visible:
            self.show(listen=False)
        if self.settings.speak_replies:
            self.speaker.say(reply)

    def _show_confirm(self, summary: str):
        _ex_style(self.bar_hwnd, remove=WS_EX_TRANSPARENT | WS_EX_NOACTIVATE)
        self.set_status(f"Jarvis wants to: {summary}")
        self.confirm_row.pack(fill="x", pady=(6, 0))
        self.bar.deiconify()
        self.bar.focus_force()
        self.allow_btn.focus_set()
        self.bar.bind("<Return>", lambda _e: self._answer_confirm(True))
        self.bar.bind("<Escape>", lambda _e: self._answer_confirm(False))

    def _answer_confirm(self, allowed: bool):
        self.confirm_row.pack_forget()
        self.bar.unbind("<Return>")
        self.bar.unbind("<Escape>")
        if self._confirm_wait:
            ev, box = self._confirm_wait
            box[0] = allowed
            self._confirm_wait = None
            if allowed:
                _set_foreground(self.prev_foreground)
                _ex_style(self.bar_hwnd, add=WS_EX_TRANSPARENT | WS_EX_NOACTIVATE)
            ev.set()

    # ------------------------------------------------------------ settings, hotkey, tray
    def open_settings(self, welcome: bool = False):
        SettingsWindow(self, welcome)

    def register_hotkey(self):
        if self.hotkey_thread:
            self.hotkey_thread.close()
        t = HotkeyThread(self.settings.hotkey, lambda: self.post(self.on_hotkey))
        t.start()
        t.ready.wait(2)
        self.hotkey_thread = t
        if t.error:
            self.post(self.show, False)
            self.post(self.set_status, t.error)

    def _start_tray(self):
        try:
            import pystray
            from PIL import Image, ImageDraw
        except ImportError:
            return
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.ellipse((4, 4, 60, 60), fill=(79, 140, 255, 255))
        d.ellipse((22, 22, 42, 42), fill=(255, 255, 255, 255))
        menu = pystray.Menu(
            pystray.MenuItem(f"Ask {APP_NAME} ({self.settings.hotkey.title()})", lambda: self.post(self.show), default=True),
            pystray.MenuItem("Start a new conversation", lambda: self.post(self.agent.new_conversation)),
            pystray.MenuItem("Settings", lambda: self.post(self.open_settings)),
            pystray.MenuItem(f"Quit {APP_NAME}", lambda: self.post(self.quit)),
        )
        self.tray = pystray.Icon(APP_NAME, img, APP_NAME, menu)
        self.tray.run_detached()

    def quit(self):
        self.agent.stop.set()
        self.esc.quit()
        if self.hotkey_thread:
            self.hotkey_thread.close()
        if self.tray:
            self.tray.stop()
        self.speaker.stop()
        self.root.destroy()

    def run(self):
        self.root.after(30, self._pump)
        self.register_hotkey()
        self._start_tray()
        if self.settings.voice:
            self.voice.preload()
        first_run = not get_api_key() and not self.settings.demo
        if first_run:
            self.open_settings(welcome=True)
        else:
            self.show(listen=False)
            self.set_reply(f"Ready. Press {self.settings.hotkey.title()} and talk, or type here.")
        self.root.mainloop()


def _friendly_error(e: Exception) -> str:
    name = type(e).__name__
    msg = str(e)
    if name == "AuthenticationError":
        return "The API key was rejected. Check it in Settings."
    if name == "PermissionDeniedError":
        return "This key can't use that model or computer use. Check your Anthropic account."
    if name == "RateLimitError":
        return "Anthropic says slow down (rate limit). Try again in a minute."
    if name in ("APIConnectionError", "APITimeoutError"):
        return "Couldn't reach Anthropic. Check your internet connection."
    if name == "BadRequestError":
        return f"The request was rejected: {msg[:300]}"
    return msg or name
