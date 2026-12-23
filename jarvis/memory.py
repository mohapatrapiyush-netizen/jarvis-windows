"""Jarvis's memory: short facts and preferences it keeps between tasks and chats, which you can view and edit.

Memories live in %APPDATA%\\Jarvis\\memory.json. Every agent (Claude or local, Act or Chat) gets them in its
system prompt. Jarvis learns in two ways:
- you tell it: "remember that I use Chrome for work", "forget the Chrome thing", "what do you remember?";
- it notices something lasting while working and ends its reply with [remember: ...]; the marker is taken out of
  the reply and the note is saved (Settings: "learn automatically").
Nothing that looks like a password, card number or code is ever stored.
"""
from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .config import app_dir

MAX_ITEMS = 60
MAX_LEN = 200
PROMPT_CHARS = 3000  # how much memory goes into a system prompt

REMEMBER_RULE = """Memory: you keep short notes between conversations. When you learn something lasting and \
useful about the user or this PC (a preference, a name they use, where something is, a way that works on this \
PC), end your reply with a line [remember: the fact in one short sentence]. At most two per reply, only new \
things, and never passwords, codes, card or account numbers. Don't mention the marker; it is removed before the \
user sees your reply."""

MARKER = re.compile(r"\[\s*remember\s*:\s*([^\]\n]{3,300})\]", re.IGNORECASE)
SECRET = re.compile(r"password|passcode|\bpin\b|\botp\b|cvv|api[ _-]?key|secret|token|\b(?:\d[ -]?){12,19}\b",
                    re.IGNORECASE)

# Things you say to Jarvis about its memory, handled on the PC without asking a model.
REMEMBER_CMD = re.compile(r"^\s*(?:please\s+)?(?:remember|note|keep in mind)(?:\s+that)?\s*[:,]?\s+(.{3,})$",
                          re.IGNORECASE | re.DOTALL)
FORGET_CMD = re.compile(r"^\s*(?:please\s+)?forget(?:\s+(?:that|about|the))?\s+(.{2,})$", re.IGNORECASE)
LIST_CMD = re.compile(r"^\s*(?:what do you (?:remember|know about me)|show (?:me )?(?:your )?memor(?:y|ies)|"
                      r"open (?:your )?memory)\s*\??\s*$", re.IGNORECASE)


@dataclass
class Memory:
    text: str
    source: str = "you"  # you (you told it) or learned (it noticed while working)
    created: float = field(default_factory=time.time)


def path() -> Path:
    return app_dir() / "memory.json"


def clean(text: str) -> str:
    text = " ".join(str(text).split()).strip(" .")
    return text[:MAX_LEN]


def is_secret(text: str) -> bool:
    return bool(SECRET.search(text))


class MemoryStore:
    def __init__(self, file: Path | None = None):
        self.file = file
        self.items: list[Memory] = []
        self._lock = threading.Lock()
        self.load()

    def _path(self) -> Path:
        return self.file or path()

    def load(self) -> None:
        try:
            data = json.loads(self._path().read_text(encoding="utf-8"))
            self.items = [Memory(**{k: v for k, v in d.items() if k in ("text", "source", "created")})
                          for d in data.get("items", []) if isinstance(d, dict) and d.get("text")]
        except (OSError, ValueError, TypeError):
            self.items = []

    def save(self) -> None:
        with self._lock:
            data = {"items": [asdict(m) for m in self.items]}
        try:
            self._path().write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    def add(self, text: str, source: str = "you") -> Memory | None:
        """Keep a note. Returns None for duplicates and anything that looks secret."""
        text = clean(text)
        if len(text) < 3 or is_secret(text):
            return None
        low = text.lower()
        with self._lock:
            for m in self.items:
                if m.text.lower() == low:
                    return None
            m = Memory(text, source)
            self.items.append(m)
            del self.items[:-MAX_ITEMS]
        self.save()
        return m

    def forget(self, words: str) -> list[Memory]:
        """Remove the notes that contain these words (all of them, any order)."""
        keys = [w for w in re.findall(r"\w+", words.lower()) if w not in ("the", "a", "an", "that", "thing", "about")]
        if not keys:
            return []
        with self._lock:
            gone = [m for m in self.items if all(k in m.text.lower() for k in keys)]
            self.items = [m for m in self.items if m not in gone]
        if gone:
            self.save()
        return gone

    def replace_all(self, lines: list[str]) -> None:
        """From the editor: one note per line, in order."""
        old = {m.text: m for m in self.items}
        keep: list[Memory] = []
        for line in lines:
            t = clean(line.lstrip("-•* "))
            if len(t) >= 3 and not is_secret(t) and t not in [m.text for m in keep]:
                keep.append(old.get(t) or Memory(t, "you"))
        with self._lock:
            self.items = keep[-MAX_ITEMS:]
        self.save()

    def prompt(self) -> str:
        """The part of a system prompt that tells the model what it remembers."""
        if not self.items:
            return ""
        lines, size = [], 0
        for m in reversed(self.items):  # newest first, until the budget runs out
            size += len(m.text) + 3
            if size > PROMPT_CHARS:
                break
            lines.append(f"- {m.text}")
        return "What you remember about the user and this PC (from earlier conversations):\n" + \
            "\n".join(reversed(lines))


def take_markers(text: str) -> tuple[str, list[str]]:
    """Pull [remember: ...] notes out of a reply. Returns (reply without them, notes)."""
    notes = [clean(m) for m in MARKER.findall(text or "")]
    if not notes:
        return text, []
    rest = MARKER.sub("", text)
    rest = re.sub(r"[ \t]+\n", "\n", rest)
    rest = re.sub(r"\n{3,}", "\n\n", rest).strip()
    return rest, [n for n in notes if n][:2]


def command(text: str) -> tuple[str, str] | None:
    """("remember", fact) / ("forget", words) / ("list", "") for memory requests, else None."""
    t = text.strip()
    if LIST_CMD.match(t):
        return "list", ""
    if re.match(r"^\s*(?:please\s+)?(?:remember|note|keep in mind)\b.*\b(?:skill)\b", t, re.IGNORECASE):
        return None  # "remember this as a skill" is a skills request
    m = REMEMBER_CMD.match(t)
    if m and not re.match(r"^\s*(?:to|me to)\b", m.group(1), re.IGNORECASE):
        # "remember to buy milk" is a reminder, not a fact about you: leave it to the model.
        return "remember", m.group(1).strip()
    m = FORGET_CMD.match(t)
    if m and not re.search(r"\bskill\b", m.group(1), re.IGNORECASE):
        return "forget", m.group(1).strip()
    return None
