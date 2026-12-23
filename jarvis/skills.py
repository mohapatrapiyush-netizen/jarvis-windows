"""Skills: ways of doing something that Jarvis saved and can reuse by name.

After a task, say "save that as a skill called check my inbox". Jarvis writes the steps it took (what it saw and
what it did) to %APPDATA%\\Jarvis\\skills\\<name>.md, a plain text file you can edit. Next time, "check my inbox"
(or "use the check my inbox skill") runs a task with those steps as its guide, so it doesn't have to work it
out again. The models also see the list of skill names, and Settings has an editor.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from pathlib import Path

from .config import app_dir

SAVE_CMD = re.compile(
    r"^\s*(?:please\s+)?(?:save|remember|keep|store)\s+(?:that|this|it|how you did (?:that|this|it))"
    r"(?:\s+task)?\s+as\s+(?:a\s+|the\s+)?skill(?:\s+(?:called|named))?\s*[:,]?\s*[\"“']?(.{2,60}?)[\"”']?\s*[.!]?\s*$",
    re.IGNORECASE)
LIST_CMD = re.compile(r"^\s*(?:what|which)\s+skills\s+(?:do\s+you\s+have|have\s+you\s+got|are\s+there)\s*\??\s*$|"
                      r"^\s*(?:show|list)\s+(?:me\s+)?(?:your\s+|my\s+)?skills\s*$", re.IGNORECASE)
DELETE_CMD = re.compile(r"^\s*(?:please\s+)?(?:forget|delete|remove)\s+(?:the\s+)?skill\s+[\"“']?(.{2,60}?)[\"”']?"
                        r"\s*$|^\s*(?:please\s+)?(?:forget|delete|remove)\s+(?:the\s+)?[\"“']?(.{2,60}?)[\"”']?"
                        r"\s+skill\s*$", re.IGNORECASE)
USE_CMD = re.compile(r"^\s*(?:please\s+)?(?:use|run|do)\s+(?:the\s+|my\s+)?(?:skill\s+[\"“']?(.{2,60}?)[\"”']?|"
                     r"[\"“']?(.{2,60}?)[\"”']?\s+skill)\s*(?:[:,-]\s*(.*))?$", re.IGNORECASE | re.DOTALL)
MAX_STEPS = 40


@dataclass
class Skill:
    name: str
    when: str  # one line: what it does / when to use it
    steps: str  # the guide, one step per line
    file: Path | None = None

    def text(self) -> str:
        return f"# {self.name}\n\nUse it to: {self.when}\n\n## Steps\n\n{self.steps.strip()}\n"

    def guide(self) -> str:
        """What goes into a task that uses this skill."""
        return (f"You have a saved skill for this, \"{self.name}\" ({self.when}). These steps worked before; follow "
                f"them, but check the screen as you go, since things may have moved:\n{self.steps.strip()}")


def folder() -> Path:
    d = app_dir() / "skills"
    d.mkdir(parents=True, exist_ok=True)
    return d


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return s[:50] or "skill"


def norm(name: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", name.lower()))


def parse(text: str, file: Path | None = None) -> Skill | None:
    lines = text.strip().splitlines()
    if not lines:
        return None
    name = lines[0].lstrip("# ").strip()
    when = ""
    m = re.search(r"^Use it to:\s*(.+)$", text, re.MULTILINE)
    if m:
        when = m.group(1).strip()
    steps = text.split("## Steps", 1)[1].strip() if "## Steps" in text else "\n".join(lines[1:]).strip()
    return Skill(name, when or name, steps, file) if name else None


def from_task(name: str, request: str, trace: list) -> Skill:
    """Turn a finished task's trace into a skill: what it saw and did, in order (no repeats)."""
    steps: list[str] = []
    n = 0
    for _at, kind, text in trace:
        text = " ".join(str(text).split())
        if kind in ("think", "say"):
            n += 1
            steps.append(f"{n}. {text}")
        elif kind == "act":
            line = f"   - {text}"
            if not steps or steps[-1] != line:
                steps.append(line)
        if n >= MAX_STEPS:
            break
    body = "\n".join(steps) or "1. (No steps were recorded. Write them here.)"
    return Skill(name.strip(), " ".join(request.split())[:160], body)


class SkillStore:
    def __init__(self, directory: Path | None = None):
        self.directory = directory

    def _dir(self) -> Path:
        if self.directory:
            self.directory.mkdir(parents=True, exist_ok=True)
            return self.directory
        return folder()

    def all(self) -> list[Skill]:
        out = []
        for f in sorted(self._dir().glob("*.md")):
            try:
                sk = parse(f.read_text(encoding="utf-8"), f)
            except OSError:
                continue
            if sk:
                out.append(sk)
        return out

    def save(self, skill: Skill) -> Path:
        f = skill.file or self._dir() / f"{slug(skill.name)}.md"
        f.write_text(skill.text(), encoding="utf-8")
        skill.file = f
        return f

    def delete(self, name: str) -> Skill | None:
        sk = self.find(name)
        if sk and sk.file:
            try:
                sk.file.unlink()
            except OSError:
                return None
        return sk

    def find(self, name: str) -> Skill | None:
        want = norm(name)
        if not want:
            return None
        skills = self.all()
        for sk in skills:
            if norm(sk.name) == want:
                return sk
        for sk in skills:  # "the inbox skill" finds "check my inbox"
            if want in norm(sk.name):
                return sk
        return None

    def match(self, request: str) -> Skill | None:
        """A skill whose whole name appears in the request ("check my inbox and reply to Sam")."""
        text = f" {norm(request)} "
        best = None
        for sk in self.all():
            n = norm(sk.name)
            if len(n) >= 4 and f" {n} " in text and (best is None or len(n) > len(norm(best.name))):
                best = sk
        return best

    def prompt(self) -> str:
        skills = self.all()
        if not skills:
            return ""
        lines = [f"- {sk.name}: {sk.when}" for sk in skills[:30]]
        return ("Saved skills (the user can run one by name, and its steps are then given to you):\n"
                + "\n".join(lines))


def command(text: str) -> tuple[str, str, str] | None:
    """("save", name, "") / ("list", "", "") / ("delete", name, "") / ("use", name, rest) or None."""
    t = text.strip()
    m = SAVE_CMD.match(t)
    if m:
        return "save", m.group(1).strip(" .\"'"), ""
    if LIST_CMD.match(t):
        return "list", "", ""
    m = DELETE_CMD.match(t)
    if m:
        return "delete", (m.group(1) or m.group(2) or "").strip(), ""
    m = USE_CMD.match(t)
    if m:
        return "use", (m.group(1) or m.group(2) or "").strip(), (m.group(3) or "").strip()
    return None


def stamp() -> str:
    return time.strftime("%Y-%m-%d %H:%M")
