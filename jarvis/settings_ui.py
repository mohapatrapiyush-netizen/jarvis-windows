"""The settings window: General, Appearance, Voice, AI and Privacy tabs."""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import ttk

from . import APP_NAME, __version__
from .config import (UI_SIZES, EFFORTS, GEMINI_MODELS, LOCAL_BACKENDS, MODELS, MODES, PERSONALITIES, PROVIDERS, app_dir,
                     get_api_key, get_gemini_key, set_api_key, set_gemini_key)
from .speech import NATURAL_VOICES, windows_voices
from .theme import THEMES, Palette, palette

MODE_LABELS = {"chat": "Chat: just talk, no clicking", "act": "Act: do it for me", "confirm": "Confirm: ask before each step", "point": "Point: only show me where"}
PERSONALITY_LABELS = {"butler": "Butler: calm, British, a little dry", "friendly": "Friendly: warm and casual",
                      "concise": "Concise: as few words as possible"}


def style_ttk(root: tk.Misc, p: Palette) -> None:
    st = ttk.Style(root)
    st.theme_use("clam")
    st.configure(".", background=p.bg, foreground=p.fg, fieldbackground=p.surface, bordercolor=p.border,
                 lightcolor=p.bg, darkcolor=p.bg, troughcolor=p.surface2, focuscolor=p.accent,
                 selectbackground=p.accent, selectforeground=p.on_accent, font=("Segoe UI", 10))
    st.configure("TNotebook", background=p.bg, borderwidth=0, tabmargins=(8, 8, 8, 0))
    st.configure("TNotebook.Tab", background=p.bg, foreground=p.muted, padding=(14, 6), borderwidth=0,
                 font=("Bahnschrift", 10))
    st.map("TNotebook.Tab", background=[("selected", p.surface)], foreground=[("selected", p.accent)])
    st.configure("TFrame", background=p.surface)
    st.configure("TLabel", background=p.surface, foreground=p.fg)
    st.configure("Muted.TLabel", background=p.surface, foreground=p.muted, font=("Segoe UI", 9))
    st.configure("Head.TLabel", background=p.surface, foreground=p.accent, font=("Bahnschrift SemiBold", 11))
    st.configure("TCheckbutton", background=p.surface, foreground=p.fg)
    st.map("TCheckbutton", background=[("active", p.surface)], indicatorcolor=[("selected", p.accent)])
    st.configure("TRadiobutton", background=p.surface, foreground=p.fg)
    st.map("TRadiobutton", background=[("active", p.surface)], indicatorcolor=[("selected", p.accent)])
    st.configure("TEntry", fieldbackground=p.surface2, foreground=p.fg, insertcolor=p.fg, padding=5)
    st.configure("TCombobox", fieldbackground=p.surface2, foreground=p.fg, background=p.surface2,
                 arrowcolor=p.accent, padding=4)
    st.map("TCombobox", fieldbackground=[("readonly", p.surface2)], foreground=[("readonly", p.fg)])
    root.option_add("*TCombobox*Listbox.background", p.surface2)
    root.option_add("*TCombobox*Listbox.foreground", p.fg)
    root.option_add("*TCombobox*Listbox.selectBackground", p.accent)
    root.option_add("*TCombobox*Listbox.selectForeground", p.on_accent)
    st.configure("TSpinbox", fieldbackground=p.surface2, foreground=p.fg, arrowcolor=p.accent)
    st.configure("Horizontal.TScale", background=p.surface, troughcolor=p.surface2)
    st.configure("TButton", background=p.surface2, foreground=p.fg, padding=(12, 6), borderwidth=0)
    st.map("TButton", background=[("active", p.border)])
    st.configure("Accent.TButton", background=p.accent, foreground=p.on_accent, font=("Segoe UI Semibold", 10))
    st.map("Accent.TButton", background=[("active", p.accent2)])


class SettingsWindow:
    def __init__(self, app, welcome: bool = False, tab: str | None = None):
        self.app = app
        s = app.settings
        self._character_before = s.character
        p = app.p
        w = self.win = tk.Toplevel(app.root)
        w.title(f"{APP_NAME} settings")
        w.configure(bg=p.bg)
        w.attributes("-topmost", True)
        style_ttk(w, p)
        app.apply_window_chrome(w)

        head = tk.Frame(w, bg=p.bg)
        head.pack(fill="x", padx=18, pady=(14, 0))
        tk.Label(head, text="J.A.R.V.I.S.", bg=p.bg, fg=p.accent, font=("Bahnschrift SemiBold", 16)).pack(side="left")
        tk.Label(head, text="  settings", bg=p.bg, fg=p.muted, font=("Bahnschrift", 12)).pack(side="left", pady=(4, 0))
        if welcome:
            tk.Label(w, text="Welcome. Paste an Anthropic API key on the AI tab to start, or tick Demo there to try "
                     "Jarvis without one.", bg=p.bg, fg=p.fg, wraplength=int(520 * app.dpi), justify="left",
                     font=("Segoe UI", 10)).pack(fill="x", padx=18, pady=(8, 0))

        # Save and Cancel sit at the bottom, packed first so they stay visible however small the window is.
        bar = self._bar = tk.Frame(w, bg=p.bg)
        bar.pack(side="bottom", fill="x", padx=18, pady=(0, 14))
        nb = self.nb = ttk.Notebook(w)
        nb.pack(fill="both", expand=True, padx=10, pady=10)
        self.v = {}
        tabs = {}
        self._canvases = []
        for name in ("General", "Appearance", "Voice", "AI", "Privacy"):
            page = ttk.Frame(nb)
            nb.add(page, text=name)
            f = self._scrolling(page)
            f.columnconfigure(1, weight=1)
            tabs[name] = f
            f._row = 0  # type: ignore[attr-defined]

        # ---------------- General
        g = tabs["General"]
        self._head(g, "You")
        self._entry(g, "What should Jarvis call you?", "user_name", s.user_name)
        self._combo(g, "Personality", "personality", s.personality, PERSONALITY_LABELS)
        self._head(g, "Behaviour")
        self._combo(g, "Mode", "mode", s.mode, MODE_LABELS)
        self._entry(g, "Shortcut", "hotkey", s.hotkey, hint="For example ctrl+space or ctrl+alt+j")
        self._spin(g, "Follow-up window (seconds)", "follow_up_seconds", s.follow_up_seconds, 0, 3600, 30)
        self._check(g, "Start Jarvis when I sign in to Windows", "start_with_windows", s.start_with_windows)
        self._check(g, "Let me keep using the mouse while Jarvis works", "share_mouse", s.share_mouse,
                    "Jarvis borrows the pointer for a split second per click and puts it back, and gives your "
                    "window the keyboard back after typing. Off: it moves your mouse, and moving it pauses Jarvis.")

        # ---------------- Appearance
        a = tabs["Appearance"]
        self._head(a, "Character")
        self._character_picker(a, s.character)
        self._head(a, "Theme")
        self._theme_picker(a, s.theme)
        self._radio(a, "Mode", "appearance", s.appearance, {"dark": "Dark", "light": "Light", "system": "Match Windows"})
        self._head(a, "Avatar and panel")
        self._combo(a, "Interface size", "ui_size_pct", s.ui_size_pct, UI_SIZES,
                    hint="Jarvis follows the scaling of the screen it sits on. Pick smaller if it looks too big. "
                         "Applies the next time Jarvis starts.")
        self._scale(a, "Avatar size", "avatar_size", s.avatar_size, 56, 140)
        self._scale(a, "Panel opacity (%)", "opacity_pct", round(s.opacity * 100), 60, 100)
        self._check(a, "Open the panel expanded", "panel_expanded", s.panel_expanded)
        self._head(a, "Screen sharing")
        self._check(a, "Show Jarvis in screen shares and recordings", "show_in_screen_share", s.show_in_screen_share,
                    hint="Off: Jarvis is invisible to Teams, Zoom, Meet and screen recorders, so only you see it. "
                         "On: people watching your screen see Jarvis too. Either way Jarvis never sees itself.")

        # ---------------- Voice
        vtab = tabs["Voice"]
        self._head(vtab, "Listening")
        self._check(vtab, "Talk to Jarvis with my microphone", "voice", s.voice,
                    hint="Speech is turned into text on this PC. Your voice is never sent anywhere.")
        self._combo(vtab, "Speech recognition", "whisper_model", s.whisper_model,
                    {"tiny.en": "Tiny (fastest)", "base.en": "Base (recommended)", "small.en": "Small (more accurate)",
                     "small": "Small, any language", "medium": "Medium, any language (slow)"})
        self._head(vtab, "Speaking")
        self._check(vtab, "Read replies aloud", "speak_replies", s.speak_replies)
        self._combo(vtab, "Voice engine", "tts_engine", s.tts_engine,
                    {"natural": "Natural (Microsoft neural voices, online)", "windows": "Windows (offline)"},
                    on_change=self._engine_changed)
        self.voice_combo = self._combo(vtab, "Voice", "tts_voice", s.tts_voice, self._voice_options(s.tts_engine))
        self._scale(vtab, "Speed", "tts_rate", s.tts_rate, -50, 50)
        self._scale(vtab, "Pitch", "tts_pitch", s.tts_pitch, -20, 20)
        row = vtab._row  # type: ignore[attr-defined]
        ttk.Button(vtab, text="▶  Preview voice", command=self._preview).grid(row=row, column=1, sticky="w", pady=6)
        vtab._row += 1  # type: ignore[attr-defined]
        ttk.Label(vtab, text="Natural voices send the reply text (never your voice or screen) to Microsoft's speech "
                  "service. If it can't be reached, Jarvis uses the Windows voice.", style="Muted.TLabel",
                  wraplength=int(430 * self.app.dpi)).grid(row=vtab._row, column=0, columnspan=2, sticky="w", pady=(6, 0))  # type: ignore

        # ---------------- AI
        ai = tabs["AI"]
        self._head(ai, "Which AI")
        self._combo(ai, "Use", "provider", s.provider, PROVIDERS)
        self._head(ai, "Claude (Anthropic)")
        self._entry(ai, "API key", "api_key", "", show="•",
                    hint=("Saved in Windows Credential Manager. Leave blank to keep the current key."
                          if get_api_key() else "Get one at console.anthropic.com."))
        self._combo(ai, "Claude model", "model", s.model, MODELS)
        self._combo(ai, "Effort", "effort", s.effort,
                    {"low": "Low (quickest)", "medium": "Medium (recommended)", "high": "High",
                     "xhigh": "Extra high", "max": "Max (slowest)"})
        self._check(ai, "Fast mode (Opus 5.5 and Fable 5.2, about twice the price)", "fast_mode", s.fast_mode)
        self._head(ai, "Multitasking")
        self._spin(ai, "Tasks that can run at once", "max_parallel", s.max_parallel, 1, 8, 1,
                   hint="Type several requests on separate lines, or ask while one is running. Tasks think in "
                        "parallel and take turns on the mouse and keyboard.")
        self._spin(ai, "Max steps per task", "max_turns", s.max_turns, 5, 200, 5)
        self._combo(ai, "Screenshot detail", "screenshot_long_edge", str(s.screenshot_long_edge),
                    {"1024": "Low (cheapest)", "1366": "Standard", "1600": "High", "1920": "Highest"})
        self._head(ai, "Google Gemini (free tier)")
        self._entry(ai, "Gemini API key", "gemini_key", "", show="•",
                    hint=("Saved in Windows Credential Manager. Leave blank to keep the current key."
                          if get_gemini_key() else "Free, no card needed: aistudio.google.com/apikey. Then set Use to "
                          "Google Gemini above."))
        self._combo(ai, "Gemini model", "gemini_model", s.gemini_model, GEMINI_MODELS)
        self._hint(ai, "Privacy: on the free tier Google may use what Jarvis sends, including pictures of your "
                         "screen, to improve its products. Don't use it with email, banking, work or client data "
                         "open. Jarvis only uses Gemini when you pick it under Use, never as a fallback. The free "
                         "tier has per-minute and per-day limits.")
        self._head(ai, "Local model")
        self._combo(ai, "Run it with", "local_backend", s.local_backend, LOCAL_BACKENDS)
        self._local_model_picker(ai, "LM Studio model", "lmstudio_model", s.lmstudio_model, "lmstudio",
                                 "lmstudio_url",
                                 hint="The models you've downloaded in LM Studio. Pick one that sees the screen. "
                                      "LM Studio loads it on first use. Its server must be running.")
        self._entry(ai, "LM Studio address", "lmstudio_url", s.lmstudio_url)
        self._local_model_picker(ai, "FastFlowLM (NPU) model", "fastflowlm_model", s.fastflowlm_model, "fastflowlm",
                                 "fastflowlm_url",
                                 hint="Runs on the Ryzen AI NPU, so your graphics stay free. Needs FastFlowLM "
                                      "(github.com/ROCm/FastFlowLM) and a model with vision and tools, like "
                                      "qwen3vl-it:4b ('flm pull qwen3vl-it:4b'). Jarvis starts its server for you.")
        self._entry(ai, "FastFlowLM address", "fastflowlm_url", s.fastflowlm_url)
        self._local_model_picker(ai, "Ollama model", "local_model", s.local_model, "ollama", "local_url",
                                 hint="The models you've pulled in Ollama ('ollama pull <name>').")
        self._entry(ai, "Ollama address", "local_url", s.local_url)
        self._combo(ai, "Local screenshot size", "local_screenshot", str(s.local_screenshot),
                    {"640": "Small (fastest)", "768": "Medium (default)", "1024": "Large", "1280": "Largest (slow)"})
        self._check(ai, "Demo mode (no key, nothing leaves this PC)", "demo", s.demo)

        # ---------------- Privacy
        pv = tabs["Privacy"]
        self._head(pv, "What leaves this PC")
        for line in ("While a task runs: your request and screenshots of your main screen go to Anthropic.",
                     "With a local model, screenshots stay on this PC (Ollama or LM Studio runs here).",
                     "Nothing is captured or sent when Jarvis is idle.",
                     "Your voice is transcribed on this PC and never sent.",
                     "With the natural voice on, reply text goes to Microsoft's speech service.",
                     "Your API key is kept in Windows Credential Manager."):
            ttk.Label(pv, text="•  " + line, wraplength=int(440 * self.app.dpi)).grid(row=pv._row, column=0, columnspan=2, sticky="w",
                                                                pady=2)  # type: ignore[attr-defined]
            pv._row += 1  # type: ignore[attr-defined]
        ttk.Button(pv, text="Open Jarvis data folder", command=lambda: os.startfile(app_dir())).grid(
            row=pv._row, column=0, sticky="w", pady=(12, 0))  # type: ignore[attr-defined]

        # ---------------- buttons
        tk.Label(bar, text=f"{APP_NAME} {__version__}", bg=p.bg, fg=p.muted, font=("Segoe UI", 9)).pack(side="left")
        self._more = tk.Label(bar, text="", bg=p.bg, fg=p.accent, font=("Segoe UI Semibold", 9))
        self._more.pack(side="left", padx=(14, 0))
        ttk.Button(bar, text="Save", style="Accent.TButton", command=self.save).pack(side="right")
        ttk.Button(bar, text="Cancel", command=self.cancel).pack(side="right", padx=8)
        w.bind("<Escape>", lambda _e: self.cancel())
        w.protocol("WM_DELETE_WINDOW", self.cancel)
        if tab:
            nb.select(list(tabs).index(tab))
        elif welcome:
            nb.select(3)
        self._fit_to_screen()
        # The wheel scrolls the open tab wherever the pointer is in the window (binding it on the canvas alone
        # stopped working as soon as the pointer was over a field).
        w.bind("<MouseWheel>", self._wheel, add="+")  # a toplevel binding sees events from every widget in it
        nb.bind("<<NotebookTabChanged>>", lambda _e: self._update_more(), add="+")
        self._update_more()
        w.focus_force()

    def _current(self):
        try:
            return self._canvases[self.nb.index("current")]
        except (tk.TclError, IndexError):
            return None

    def _wheel(self, e):
        cur = self._current()
        if cur and cur[0].winfo_height() < cur[1].winfo_reqheight():
            cur[0].yview_scroll(-1 if e.delta > 0 else 1, "units")
            self._update_more()

    def _update_more(self):
        """Say "More below" in the button bar while the open tab has settings out of sight."""
        cur = self._current()
        more = ""
        if cur:
            c, inner = cur
            if c.winfo_height() > 1 and inner.winfo_reqheight() > c.winfo_height() + 4:
                top, bottom = c.yview()
                more = "▼ More below, scroll down" if bottom < 0.995 else ("▲ More above" if top > 0.005 else "")
        if self._more.cget("text") != more:
            self._more.configure(text=more)

    def _scrolling(self, page) -> ttk.Frame:
        """A tab whose content scrolls when it is taller than the window. Returns the frame to fill."""
        p = self.app.p
        canvas = tk.Canvas(page, bg=p.surface, highlightthickness=0, borderwidth=0)
        bar = ttk.Scrollbar(page, orient="vertical", command=canvas.yview)
        def scrolled(first, last):
            bar.set(first, last)
            if hasattr(self, "_more"):
                self._update_more()

        canvas.configure(yscrollcommand=scrolled, yscrollincrement=20)
        inner = ttk.Frame(canvas, padding=16)
        item = canvas.create_window(0, 0, window=inner, anchor="nw")
        inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(item, width=e.width))
        canvas.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")

        self._canvases.append((canvas, inner))
        return inner

    def _fit_to_screen(self):
        """Size the window to its content, but never taller or wider than the screen it opens on (work area,
        so the taskbar doesn't cover Save). Tabs scroll for the rest."""
        w = self.win
        w.update_idletasks()
        want_w = max(inner.winfo_reqwidth() for _c, inner in self._canvases) + 40
        want_h = max(inner.winfo_reqheight() for _c, inner in self._canvases)
        x0, y0, sw, sh = self._work_area()
        chrome = w.winfo_reqheight() - max(c.winfo_reqheight() for c, _i in self._canvases)
        height = min(want_h + chrome, int(sh * 0.82))
        width = min(want_w, int(sw * 0.95))
        for c, _i in self._canvases:
            c.configure(width=width - 40, height=max(120, height - chrome))
        w.resizable(True, True)
        w.minsize(min(width, 420), min(height, 360))
        w.geometry(f"{width}x{height}+{x0 + (sw - width) // 2}+{y0 + max(10, (sh - height) // 3)}")

    def _work_area(self) -> tuple[int, int, int, int]:
        """(x, y, width, height) of the work area of the monitor the app is on, in Tk pixels."""
        try:
            import ctypes
            from ctypes import wintypes

            class MONITORINFO(ctypes.Structure):
                _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                            ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

            u = ctypes.windll.user32
            pt = wintypes.POINT(self.app.root.winfo_pointerx(), self.app.root.winfo_pointery())
            u.MonitorFromPoint.restype = ctypes.c_void_p
            mon = ctypes.c_void_p(u.MonitorFromPoint(pt, 2))  # MONITOR_DEFAULTTONEAREST
            mi = MONITORINFO()
            mi.cbSize = ctypes.sizeof(MONITORINFO)
            if u.GetMonitorInfoW(mon, ctypes.byref(mi)):
                r = mi.rcWork
                return r.left, r.top, r.right - r.left, r.bottom - r.top
        except Exception:
            pass
        return 0, 0, self.win.winfo_screenwidth(), self.win.winfo_screenheight() - 48

    # ------------------------------------------------------------------ field helpers
    def _next(self, f):
        r = f._row
        f._row += 1
        return r

    def _head(self, f, text):
        r = self._next(f)
        ttk.Label(f, text=text.upper(), style="Head.TLabel").grid(row=r, column=0, columnspan=2, sticky="w",
                                                                  pady=(10 if r else 0, 4))

    def _hint(self, f, text):
        r = self._next(f)
        ttk.Label(f, text=text, style="Muted.TLabel", wraplength=int(300 * self.app.dpi)).grid(row=r, column=1, sticky="w")

    def _label(self, f, text, r):
        ttk.Label(f, text=text).grid(row=r, column=0, sticky="w", padx=(0, 16), pady=4)

    def _entry(self, f, label, key, value, show=None, hint=None):
        r = self._next(f)
        self._label(f, label, r)
        var = tk.StringVar(value=value)
        ttk.Entry(f, textvariable=var, show=show or "", width=36).grid(row=r, column=1, sticky="we", pady=4)
        self.v[key] = var
        if hint:
            self._hint(f, hint)

    def _combo(self, f, label, key, value, options: dict, on_change=None, hint=None):
        r = self._next(f)
        self._label(f, label, r)
        labels = list(options.values())
        var = tk.StringVar(value=options.get(value, value))
        cb = ttk.Combobox(f, textvariable=var, values=labels, state="readonly", width=40)
        cb.grid(row=r, column=1, sticky="we", pady=4)
        cb._options = dict(options)  # type: ignore[attr-defined]
        self.v[key] = (var, cb)
        if on_change:
            cb.bind("<<ComboboxSelected>>", lambda _e: on_change())
        cb.bind("<MouseWheel>", lambda e: self._wheel(e) or "break")  # scroll the page, don't change the choice
        if hint:
            self._hint(f, hint)
        return cb

    def _check(self, f, label, key, value, hint=None):
        r = self._next(f)
        var = tk.BooleanVar(value=value)
        ttk.Checkbutton(f, text=label, variable=var).grid(row=r, column=0, columnspan=2, sticky="w", pady=3)
        self.v[key] = var
        if hint:
            r = self._next(f)
            ttk.Label(f, text=hint, style="Muted.TLabel", wraplength=int(440 * self.app.dpi)).grid(row=r, column=0, columnspan=2,
                                                                               sticky="w", padx=(24, 0))

    def _radio(self, f, label, key, value, options: dict):
        r = self._next(f)
        self._label(f, label, r)
        var = tk.StringVar(value=value)
        box = ttk.Frame(f)
        box.grid(row=r, column=1, sticky="w")
        for k, text in options.items():
            ttk.Radiobutton(box, text=text, value=k, variable=var).pack(side="left", padx=(0, 12))
        self.v[key] = var

    def _scale(self, f, label, key, value, lo, hi):
        r = self._next(f)
        self._label(f, label, r)
        var = tk.IntVar(value=value)
        box = ttk.Frame(f)
        box.grid(row=r, column=1, sticky="we")
        out = ttk.Label(box, text=str(value), width=4)
        sc = ttk.Scale(box, from_=lo, to=hi, orient="horizontal", length=int(240 * self.app.dpi),
                       command=lambda val: (var.set(round(float(val))), out.configure(text=str(round(float(val))))))
        sc.set(value)
        sc.pack(side="left")
        out.pack(side="left", padx=8)
        self.v[key] = var

    def _spin(self, f, label, key, value, lo, hi, step, hint=None):
        r = self._next(f)
        self._label(f, label, r)
        var = tk.IntVar(value=value)
        ttk.Spinbox(f, from_=lo, to=hi, increment=step, textvariable=var, width=8).grid(row=r, column=1, sticky="w")
        self.v[key] = var
        if hint:
            self._hint(f, hint)

    def _theme_picker(self, f, value):
        r = self._next(f)
        self._label(f, "Colour", r)
        var = tk.StringVar(value=value)
        box = ttk.Frame(f)
        box.grid(row=r, column=1, sticky="w", pady=4)
        self.v["theme"] = var
        self._swatches = []
        for i, name in enumerate(THEMES):
            pal = palette(name, "dark")
            cell = tk.Frame(box, bg=self.app.p.surface)
            cell.grid(row=i // 3, column=i % 3, padx=4, pady=4)
            k = self.app.dpi
            cv = tk.Canvas(cell, width=int(124 * k), height=int(46 * k), bg=pal.bg, highlightthickness=2,
                           cursor="hand2", highlightbackground=pal.accent if name == value else self.app.p.border)
            cv.pack()
            cv.create_oval(10 * k, 9 * k, 38 * k, 37 * k, outline=pal.accent, width=3)
            cv.create_oval(19 * k, 18 * k, 29 * k, 28 * k, fill=pal.accent2, outline="")
            cv.create_text(46 * k, 23 * k, text=name, anchor="w", fill=pal.fg, font=("Bahnschrift", 10))
            cv.bind("<Button-1>", lambda _e, n=name: self._pick_theme(n))
            self._swatches.append((name, cv, pal))

    def _character_picker(self, f, value):
        from .characters import CHARACTERS, Mood, draw

        r = self._next(f)
        self._label(f, "Who's on your desktop", r)
        var = tk.StringVar(value=value)
        self.v["character"] = var
        box = ttk.Frame(f)
        box.grid(row=r, column=1, sticky="w", pady=4)
        p, k = self.app.p, self.app.dpi
        self._chars = []
        for i, (cid, name) in enumerate(CHARACTERS.items()):
            cv = tk.Canvas(box, width=int(92 * k), height=int(92 * k), bg=p.surface, highlightthickness=2,
                           cursor="hand2", highlightbackground=p.accent if cid == value else p.border)
            cv.grid(row=i // 4, column=i % 4, padx=4, pady=4)
            cx, cy, rr = 46 * k, 38 * k, 26 * k
            mood = Mood(t=1.0, accent=p.accent, accent2=p.accent2, base=p.bg)
            if not draw(cv, cid, cx, cy, rr, mood):  # the orb
                cv.create_oval(cx - rr, cy - rr, cx + rr, cy + rr, fill=p.bg, outline=p.accent, width=3)
                cv.create_oval(cx - rr * 0.62, cy - rr * 0.62, cx + rr * 0.62, cy + rr * 0.62, outline=p.accent2,
                               width=2, dash=(3, 3))
                cv.create_oval(cx - rr * 0.3, cy - rr * 0.3, cx + rr * 0.3, cy + rr * 0.3, fill=p.accent2, outline="")
            cv.create_text(cx, 80 * k, text=name, fill=p.fg, font=("Segoe UI", 9))
            cv.bind("<Button-1>", lambda _e, c=cid: self._pick_character(c))
            self._chars.append((cid, cv))

    def _pick_character(self, cid):
        self.v["character"].set(cid)
        for c, cv in self._chars:
            cv.configure(highlightbackground=self.app.p.accent if c == cid else self.app.p.border)
        self.app.settings.character = cid  # show it on the avatar right away (Cancel puts it back)

    def _local_model_picker(self, f, label, key, value, backend, url_key, hint=None):
        """An editable list of the models the local server has; filled in the background."""
        r = self._next(f)
        self._label(f, label, r)
        var = tk.StringVar(value=value)
        row = ttk.Frame(f)
        row.grid(row=r, column=1, sticky="we", pady=4)
        cb = ttk.Combobox(row, textvariable=var, values=[value], width=34)
        cb.pack(side="left", fill="x", expand=True)
        info = ttk.Label(f, text="Looking for models…", style="Muted.TLabel", wraplength=int(440 * self.app.dpi))
        ttk.Button(row, text="↻", width=3,
                   command=lambda: self._load_models(backend, url_key, var, cb, info)).pack(side="left", padx=(6, 0))
        r2 = self._next(f)
        info.grid(row=r2, column=1, sticky="w")
        self.v[key] = var
        cb._models = {}  # type: ignore[attr-defined]
        cb.bind("<<ComboboxSelected>>", lambda _e: self._describe_model(var, cb, info))
        if hint:
            self._hint(f, hint)
        self._load_models(backend, url_key, var, cb, info)

    def _load_models(self, backend, url_key, var, cb, info):
        from .local_agent import list_local_models

        url = self.v[url_key].get() if url_key in self.v else getattr(self.app.settings, url_key)
        info.configure(text="Looking for models…")

        def work():
            try:
                if backend == "fastflowlm" and self.app.settings.local_backend == "fastflowlm":
                    from .local_agent import start_fastflowlm

                    start_fastflowlm(url, self.app.settings.fastflowlm_model)
                models, err = list_local_models(backend, url, timeout=3.0), None
            except Exception:
                models, err = [], ("LM Studio's server isn't running. Open LM Studio > Developer > Start server, "
                                   "then press ↻." if backend == "lmstudio" else
                                   "FastFlowLM's server isn't running. Run: flm serve qwen3vl-it:4b, then press ↻."
                                   if backend == "fastflowlm" else
                                   "Ollama isn't running. Start the Ollama app, then press ↻.")
            # Back on the UI thread (Tk isn't thread-safe): the app's queue runs it there.
            self.app.post(self._models_loaded, models, err, var, cb, info)

        threading.Thread(target=work, daemon=True).start()

    def _models_loaded(self, models, err, var, cb, info):
        try:
            if err:
                info.configure(text=err)
                return
            cb._models = {m["id"]: m for m in models}  # type: ignore[attr-defined]
            cb.configure(values=list(cb._models))  # type: ignore[attr-defined]
            if not models:
                info.configure(text="No chat models downloaded yet.")
                return
            self._describe_model(var, cb, info, count=len(models))
        except tk.TclError:
            pass  # the window was closed meanwhile

    def _describe_model(self, var, cb, info, count: int | None = None):
        from .local_agent import model_label

        m = cb._models.get(var.get().strip())  # type: ignore[attr-defined]
        found = f"{count} model{'s' if count != 1 else ''} found. " if count else ""
        if m is None:
            info.configure(text=found + "This one isn't downloaded on this server.")
        else:
            bits = model_label(m)[len(m["id"]):].strip(" ()")
            info.configure(text=found + (f"Selected: {bits}." if bits else ""))

    def _pick_theme(self, name):
        self.v["theme"].set(name)
        for n, cv, pal in self._swatches:
            cv.configure(highlightbackground=pal.accent if n == name else self.app.p.border)

    def _voice_options(self, engine: str) -> dict:
        if engine == "windows":
            names = windows_voices() or ["Microsoft David Desktop", "Microsoft Zira Desktop"]
            return {n: n for n in names}
        return dict(NATURAL_VOICES)

    def _engine_changed(self):
        engine = self._value("tts_engine")
        opts = self._voice_options(engine)
        var, cb = self.v["tts_voice"]
        cb._options = opts  # type: ignore[attr-defined]
        cb.configure(values=list(opts.values()))
        var.set(list(opts.values())[0])

    def _value(self, key):
        v = self.v[key]
        if isinstance(v, tuple):
            var, cb = v
            label = var.get()
            for k, text in cb._options.items():  # type: ignore[attr-defined]
                if text == label:
                    return k
            return label
        return v.get()

    def _preview(self):
        s = self.app.settings
        saved = (s.tts_engine, s.tts_voice, s.tts_rate, s.tts_pitch)
        s.tts_engine, s.tts_voice = self._value("tts_engine"), self._value("tts_voice")
        s.tts_rate, s.tts_pitch = int(self._value("tts_rate")), int(self._value("tts_pitch"))
        name = (self._value("user_name") or "").strip() or "sir"
        self.app.speaker.say(f"Good day, {name}. All systems are online and at your service.", preview=True)
        self.win.after(200, lambda: self._restore(saved))

    def _restore(self, saved):
        s = self.app.settings
        s.tts_engine, s.tts_voice, s.tts_rate, s.tts_pitch = saved

    # ------------------------------------------------------------------ save
    def cancel(self):
        self.app.settings.character = self._character_before  # undo the live character preview
        self.win.destroy()

    def save(self):
        s = self.app.settings
        before = {k: getattr(s, k) for k in ("hotkey", "whisper_model", "theme", "appearance", "avatar_size",
                                             "opacity", "show_in_screen_share", "start_with_windows", "model")}
        key = self.v["api_key"].get().strip()
        if key and not key.startswith("sk-ant-api"):
            from tkinter import messagebox

            if not messagebox.askyesno(
                    "This doesn't look like an API key",
                    "Claude Console API keys start with sk-ant-api. Keys from a claude.ai or Claude Code sign-in "
                    "won't work. Create one at console.anthropic.com > API Keys.\n\nSave it anyway?",
                    parent=self.win):
                return
        if key:
            set_api_key(key)
        gkey = self.v["gemini_key"].get().strip()
        if gkey and (len(gkey) < 30 or any(ch.isspace() for ch in gkey) or gkey.startswith("sk-")):
            from tkinter import messagebox

            if not messagebox.askyesno("This doesn't look like a Gemini API key",
                                       "Gemini API keys from Google AI Studio are one long word of 39 or more "
                                       "letters and digits.\n\nSave it anyway?", parent=self.win):
                return
        if gkey:
            set_gemini_key(gkey)
        for k in ("user_name", "personality", "mode", "hotkey", "follow_up_seconds", "start_with_windows",
                  "theme", "appearance", "avatar_size", "panel_expanded", "show_in_screen_share", "voice",
                  "whisper_model", "speak_replies", "tts_engine", "tts_voice", "tts_rate", "tts_pitch", "model",
                  "effort", "fast_mode", "max_parallel", "max_turns", "demo", "provider", "local_model",
                  "local_url", "local_backend", "lmstudio_model", "lmstudio_url", "fastflowlm_model", "fastflowlm_url", "gemini_model", "character", "share_mouse"):
            try:
                setattr(s, k, self._value(k))
            except (tk.TclError, ValueError):
                pass
        s.screenshot_long_edge = int(self._value("screenshot_long_edge"))
        try:
            s.local_screenshot = int(self._value("local_screenshot"))
        except (tk.TclError, ValueError):
            pass
        s.opacity = int(self._value("opacity_pct")) / 100
        s.ui_size_pct = int(self._value("ui_size_pct"))
        s.hotkey = (s.hotkey or "ctrl+space").strip().lower()
        s.validate()
        s.save()
        self.win.destroy()
        self.app.settings_saved(before, key_changed=bool(key))


def set_start_with_windows(enabled: bool) -> None:
    """Add or remove a shortcut in the Startup folder."""
    if sys.platform != "win32":
        return
    startup = os.path.join(os.environ["APPDATA"], r"Microsoft\Windows\Start Menu\Programs\Startup", "Jarvis.lnk")
    if not enabled:
        try:
            os.remove(startup)
        except OSError:
            pass
        return
    if getattr(sys, "frozen", False):
        target, args, cwd = sys.executable, "", os.path.dirname(sys.executable)
    else:
        exe = sys.executable.replace("python.exe", "pythonw.exe")
        cwd = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        target, args = exe, "-m jarvis"
    script = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:J_LNK); $s.TargetPath=$env:J_TARGET; "
              "$s.Arguments=$env:J_ARGS; $s.WorkingDirectory=$env:J_CWD; $s.Save()")
    env = dict(os.environ, J_LNK=startup, J_TARGET=target, J_ARGS=args, J_CWD=cwd)
    subprocess.run(["powershell", "-NoProfile", "-Command", script], env=env, creationflags=0x08000000, timeout=30)
