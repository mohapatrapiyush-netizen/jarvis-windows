"""Repeating tasks: "every 10 minutes, check my inbox", "repeat 5 times: refresh the page".

Repeats live only while Jarvis is running. Each run is a normal task (fresh conversation), started when it is due
and the previous run of the same repeat has finished. Esc twice, "stop repeating", or the ■ button stops them.
"""
from __future__ import annotations

import itertools
import re
import time
from dataclasses import dataclass, field

MIN_INTERVAL = 10  # seconds
MAX_RUNS = 500  # a repeat with no count still stops after this many runs

UNITS = {"s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1,
         "m": 60, "min": 60, "mins": 60, "minute": 60, "minutes": 60,
         "h": 3600, "hr": 3600, "hrs": 3600, "hour": 3600, "hours": 3600}
WORD_NUMBERS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
                "eight": 8, "nine": 9, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30, "once": 1,
                "twice": 2}
_N = r"(\d+|a|an|one|two|three|four|five|six|seven|eight|nine|ten|fifteen|twenty|thirty)"
_U = r"(seconds?|secs?|s|minutes?|mins?|m|hours?|hrs?|h)"
EVERY = re.compile(rf"\bevery\s+(?:{_N}\s*)?{_U}\b", re.I)
TIMES = re.compile(rf"\b(?:repeat\s+(?:this\s+|it\s+)?)?{_N}\s+times\b|\b(twice)\b", re.I)
REPEAT_WORD = re.compile(r"^\s*(?:repeat|keep)\b(?:\s+(?:this|it|doing|on))?\s*[:,-]?\s*", re.I)
FOREVER = re.compile(r"\b(?:over and over(?: again)?|again and again|repeatedly|on repeat|(?:in|on)(?: a)? loop|"
                     r"loop (?:it|this)|^\s*loop\b|continuously|non-?stop|forever|until i say stop|"
                     r"until i stop you|until stopped)\b", re.I)
STOP = re.compile(r"^\s*(?:stop|cancel|end)\s+(?:all\s+)?(?:the\s+)?(?:repeat(?:s|ing)?|loops?)\b", re.I)


def _num(word: str | None) -> int:
    if word is None:
        return 1
    w = word.lower()
    return int(w) if w.isdigit() else WORD_NUMBERS.get(w, 1)


def is_stop_command(text: str) -> bool:
    return bool(STOP.match(text))


def parse(text: str) -> tuple[str, int, int | None] | None:
    """(task text, seconds between runs, number of runs or None for "until stopped"), or None if not a repeat.

    Seconds 0 means back to back: the next run starts as soon as the previous one finishes.
    """
    every = EVERY.search(text)
    forever = FOREVER.search(text)
    times = TIMES.search(text)
    said_repeat = bool(re.search(r"\brepeat", text, re.I))
    if times and not (said_repeat or every or forever or times.start() == len(text) - len(text.lstrip())):
        times = None  # "press tab twice" is one task, not a repeat
    if not (every or times or forever):
        return None
    interval = 0
    count: int | None = None
    rest = text
    if every:
        interval = max(MIN_INTERVAL, _num(every.group(1)) * UNITS[every.group(2).lower()])
        rest = rest.replace(every.group(0), " ")
    if times:
        count = 2 if times.group(2) else _num(times.group(1))
        rest = rest.replace(times.group(0), " ")
    if forever:
        rest = rest.replace(forever.group(0), " ")
    rest = REPEAT_WORD.sub("", rest)
    rest = re.sub(r"\s+", " ", rest).strip(" ,:;-.")
    rest = re.sub(r"^(?:and|then)\s+", "", rest, flags=re.I)
    if not rest:
        return None
    if count is None and not every and not forever:
        return None  # "repeat that" with nothing to repeat
    return rest, interval, count


SEPARATOR = re.compile(r"^\s*(?:-{3,}|={3,}|_{3,})\s*$")
_BODY = "\u2063BODY\u2063"  # stands in for the lines after the first while the first line is parsed


def split_requests(text: str) -> list[str]:
    """One message is one request, however many lines it has. A line of just "---" separates requests that
    should run as separate tasks at the same time."""
    out, cur = [], []
    for line in text.splitlines():
        if SEPARATOR.match(line):
            out.append("\n".join(cur))
            cur = []
        else:
            cur.append(line.rstrip())
    out.append("\n".join(cur))
    return [r.strip() for r in out if r.strip()]


def parse_request(text: str) -> tuple[str, int, int | None] | None:
    """parse() for a whole request: only its first line can make it a repeat ("repeat 3 times:" then the steps
    below it), so words like "twice" or "every hour" deep inside a long prompt don't turn it into one."""
    head, _, body = text.strip().partition("\n")
    body = body.strip()
    if not body:
        return parse(head)
    rep = parse(f"{head} {_BODY}")
    if not rep:
        return None
    task, interval, count = rep
    task = task.replace(_BODY, "").strip(" ,:;-.")
    return (f"{task}\n{body}" if task else body), interval, count


@dataclass
class Repeat:
    id: int
    text: str
    interval: int  # seconds between starts; 0 = back to back
    count: int | None  # None = until stopped (capped at MAX_RUNS)
    runs: int = 0
    next_at: float = field(default_factory=time.monotonic)
    task_id: int | None = None  # the run in progress
    active: bool = True

    @property
    def limit(self) -> int:
        return self.count if self.count is not None else MAX_RUNS

    def describe(self) -> str:
        how = "back to back" if not self.interval else f"every {human(self.interval)}"
        many = f"{self.count} times" if self.count is not None else "until you stop it"
        return f"{how}, {many}"

    def status(self, running: bool) -> str:
        done = f"run {self.runs}" + (f" of {self.count}" if self.count is not None else "")
        if running:
            return f"↻ {done} in progress · {self.describe()}"
        wait = max(0, int(self.next_at - time.monotonic()))
        return f"↻ {done} done · next in {human(wait)} · {self.describe()}"


def human(seconds: int) -> str:
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        m, s = divmod(seconds, 60)
        return f"{m} min" + (f" {s}s" if s and m < 5 else "")
    h, rem = divmod(seconds, 3600)
    return f"{h} h" + (f" {rem // 60} min" if rem >= 60 else "")


class Repeater:
    """Starts each repeat's runs when they're due. Call tick() about once a second from the UI thread."""

    def __init__(self, submit, is_running):
        self.submit = submit  # (text) -> task id, or a message (str) if it couldn't start
        self.is_running = is_running  # (task_id) -> bool
        self.repeats: dict[int, Repeat] = {}
        self._ids = itertools.count(1)

    def add(self, text: str, interval: int, count: int | None) -> Repeat:
        r = Repeat(next(self._ids), text, interval, count)
        self.repeats[r.id] = r
        return r

    def active(self) -> list[Repeat]:
        return [r for r in self.repeats.values() if r.active]

    def stop(self, repeat_id: int) -> None:
        r = self.repeats.get(repeat_id)
        if r:
            r.active = False

    def stop_all(self) -> int:
        n = len(self.active())
        for r in self.active():
            r.active = False
        return n

    def running(self, r: Repeat) -> bool:
        return r.task_id is not None and self.is_running(r.task_id)

    def tick(self) -> list[str]:
        """Start whatever is due. Returns messages for the user (e.g. a repeat finished)."""
        notes = []
        now = time.monotonic()
        for r in self.active():
            if self.running(r):
                continue
            if r.task_id is not None and r.interval == 0:
                r.next_at = min(r.next_at, now)  # back to back: go as soon as the last run ended
            if r.runs >= r.limit:
                r.active = False
                notes.append(f"Finished repeating “{r.text}” ({r.runs} runs).")
                continue
            if now < r.next_at:
                continue
            result = self.submit(r.text)
            if isinstance(result, str):
                r.next_at = now + 5  # busy (e.g. all task slots in use): try again shortly
                continue
            r.task_id = result
            r.runs += 1
            r.next_at = now + r.interval if r.interval else float("inf")
        return notes
