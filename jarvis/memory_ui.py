"""The "Memory & skills" window: see and edit what Jarvis remembers, and its saved skills."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from . import APP_NAME
from .settings_ui import style_ttk
from .skills import Skill, parse


class MemoryWindow:
    def __init__(self, app, tab: str = "Memory"):
        self.app = app
        s, p = app.settings, app.p
        self.memory = app.tasks.memory
        self.skills = app.tasks.skills
        w = self.win = tk.Toplevel(app.root)
        w.title(f"{APP_NAME} memory and skills")
        w.configure(bg=p.bg)
        w.attributes("-topmost", True)
        w.minsize(int(560 * app.dpi), int(460 * app.dpi))
        style_ttk(w, p)
        app.apply_window_chrome(w)
        head = tk.Frame(w, bg=p.bg)
        head.pack(fill="x", padx=18, pady=(14, 0))
        tk.Label(head, text="J.A.R.V.I.S.", bg=p.bg, fg=p.accent, font=("Bahnschrift SemiBold", 16)).pack(side="left")
        tk.Label(head, text="  memory and skills", bg=p.bg, fg=p.muted, font=("Bahnschrift", 12)).pack(
            side="left", pady=(4, 0))
        nb = self.nb = ttk.Notebook(w)
        nb.pack(fill="both", expand=True, padx=10, pady=10)

        # ---------------- Memory
        m = ttk.Frame(nb, padding=14)
        nb.add(m, text="Memory")
        self.v_on = tk.BooleanVar(value=s.memory_on)
        self.v_learn = tk.BooleanVar(value=s.learn_automatically)
        self.v_compact = tk.BooleanVar(value=s.auto_compact)
        ttk.Checkbutton(m, text="Remember things between tasks and chats", variable=self.v_on).pack(anchor="w")
        ttk.Checkbutton(m, text="Learn automatically (Jarvis adds notes it picks up while working)",
                        variable=self.v_learn).pack(anchor="w", pady=(2, 0))
        ttk.Checkbutton(m, text="Auto compaction (summarise the start of long tasks and chats instead of "
                        "forgetting it)", variable=self.v_compact).pack(anchor="w", pady=(2, 8))
        ttk.Label(m, text="One note per line. Edit, add or delete lines, then Save. Say “remember that …” or "
                  "“forget …” to Jarvis to do the same. Passwords and codes are never kept.",
                  style="Muted.TLabel", wraplength=int(520 * app.dpi)).pack(anchor="w")
        self.mem_text = self._text(m, height=12)
        self.mem_text.insert("1.0", "\n".join(x.text for x in self.memory.items))
        row = ttk.Frame(m)
        row.pack(fill="x", pady=(8, 0))
        self.mem_status = ttk.Label(row, text=self._count(), style="Muted.TLabel")
        self.mem_status.pack(side="left")
        ttk.Button(row, text="Save", style="Accent.TButton", command=self.save_memory).pack(side="right")

        # ---------------- Skills
        k = ttk.Frame(nb, padding=14)
        nb.add(k, text="Skills")
        ttk.Label(k, text="After a task, say “save that as a skill called …”. Then say its name (or “use the … "
                  "skill”) and Jarvis follows the saved steps. Edit the steps here.", style="Muted.TLabel",
                  wraplength=int(520 * app.dpi)).pack(anchor="w")
        body = ttk.Frame(k)
        body.pack(fill="both", expand=True, pady=(8, 0))
        self.lst = tk.Listbox(body, width=24, bg=p.surface2, fg=p.fg, selectbackground=p.accent,
                              selectforeground=p.on_accent, relief="flat", highlightthickness=0,
                              font=("Segoe UI", 10), activestyle="none", exportselection=False)
        self.lst.pack(side="left", fill="y")
        self.lst.bind("<<ListboxSelect>>", lambda _e: self.show_skill())
        self.skill_text = self._text(body, height=14, side="left")
        row = ttk.Frame(k)
        row.pack(fill="x", pady=(8, 0))
        self.skill_status = ttk.Label(row, text="", style="Muted.TLabel")
        self.skill_status.pack(side="left")
        ttk.Button(row, text="Save", style="Accent.TButton", command=self.save_skill).pack(side="right")
        ttk.Button(row, text="Delete", command=self.delete_skill).pack(side="right", padx=6)
        ttk.Button(row, text="New", command=self.new_skill).pack(side="right")
        self.list_skills()
        if tab == "Skills":
            nb.select(1)
        w.protocol("WM_DELETE_WINDOW", self.close)

    def _text(self, parent, height: int, side: str | None = None) -> tk.Text:
        p = self.app.p
        t = tk.Text(parent, height=height, wrap="word", bg=p.surface2, fg=p.fg, insertbackground=p.fg,
                    relief="flat", font=("Segoe UI", 10), padx=8, pady=6, undo=True,
                    selectbackground=p.accent, selectforeground=p.on_accent, highlightthickness=0)
        if side:
            t.pack(side=side, fill="both", expand=True, padx=(8, 0))
        else:
            t.pack(fill="both", expand=True, pady=(6, 0))
        return t

    def _count(self) -> str:
        n = len(self.memory.items)
        learned = sum(1 for x in self.memory.items if x.source == "learned")
        return f"{n} note{'s' if n != 1 else ''}" + (f", {learned} learned by Jarvis" if learned else "")

    def save_memory(self):
        s = self.app.settings
        s.memory_on, s.learn_automatically, s.auto_compact = (self.v_on.get(), self.v_learn.get(),
                                                              self.v_compact.get())
        s.save()
        self.memory.replace_all(self.mem_text.get("1.0", "end").splitlines())
        self.mem_text.delete("1.0", "end")
        self.mem_text.insert("1.0", "\n".join(x.text for x in self.memory.items))
        self.mem_status.configure(text="Saved · " + self._count())

    # ---------------- skills
    def list_skills(self, select: str | None = None):
        self._skills = self.skills.all()
        self.lst.delete(0, "end")
        for sk in self._skills:
            self.lst.insert("end", sk.name)
        if not self._skills:
            self.skill_text.delete("1.0", "end")
            self.skill_status.configure(text="No skills yet.")
            return
        names = [sk.name for sk in self._skills]
        i = names.index(select) if select in names else 0
        self.lst.selection_clear(0, "end")
        self.lst.selection_set(i)
        self.show_skill()

    def current(self) -> Skill | None:
        sel = self.lst.curselection()
        return self._skills[sel[0]] if sel and sel[0] < len(self._skills) else None

    def show_skill(self):
        sk = self.current()
        self.skill_text.delete("1.0", "end")
        if sk:
            self.skill_text.insert("1.0", sk.text())
            self.skill_status.configure(text=sk.file.name if sk.file else "")

    def new_skill(self):
        self.lst.selection_clear(0, "end")
        self.skill_text.delete("1.0", "end")
        self.skill_text.insert("1.0", Skill("New skill", "what it does", "1. First step\n2. Next step").text())
        self.skill_status.configure(text="Write it, then Save.")

    def save_skill(self):
        sk = parse(self.skill_text.get("1.0", "end"))
        if not sk:
            self.skill_status.configure(text="Start with a name on the first line.")
            return
        old = self.current()
        if old and old.file and old.name == sk.name:
            sk.file = old.file
        self.skills.save(sk)
        self.list_skills(select=sk.name)
        self.skill_status.configure(text=f"Saved “{sk.name}”.")

    def delete_skill(self):
        sk = self.current()
        if sk and self.skills.delete(sk.name):
            self.list_skills()
            self.skill_status.configure(text=f"Deleted “{sk.name}”.")

    def close(self):
        self.win.destroy()
