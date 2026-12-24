"""Runs up to eight Jarvis tasks at once. They think in parallel and take turns on the mouse and keyboard."""
from __future__ import annotations

import itertools
import threading
import time
import traceback
from dataclasses import dataclass, field

from .agent import Agent
from .config import Settings, get_api_key
from .desktop import Desktop
from .chat_agent import ChatAgent
from .local_agent import LocalAgent, LocalUnavailable
from .memory import MemoryStore, take_markers
from .skills import Skill, SkillStore

STOP_WORDS = {"stop", "stop it", "stop that", "stop now", "stop everything", "stop all", "stop all tasks",
              "cancel", "cancel it", "cancel that", "abort", "halt", "enough"}
CLAUDE_RETRY_AFTER = 15 * 60  # after Claude fails for billing or sign-in, use the local model this long


@dataclass
class Task:
    id: int
    text: str
    agent: Agent
    status: str = "running"  # running, done, failed, stopped
    local: bool = False  # run by the local model
    detail: str = ""
    reply: str = ""
    started: float = field(default_factory=time.monotonic)
    ended: float = 0.0
    trace: list = field(default_factory=list)  # (seconds in, kind, text): what it thought and did, step by step
    trace_total: int = 0  # lines ever added to trace (it keeps only the last 200)
    attachments: list = field(default_factory=list)  # files and pictures given with the request
    chat: bool = False  # a Chat mode message (no clicking)
    prompt: str = ""  # what the agent is asked, when it differs from text (e.g. with a saved skill's steps)
    skill: str = ""  # name of the saved skill this task follows
    learned: list = field(default_factory=list)  # notes it added to memory when it finished

    @property
    def elapsed(self) -> int:
        return int((self.ended or time.monotonic()) - self.started)

    @property
    def progress(self) -> str:
        """What a running task is doing right now, for the status line and the bubble."""
        brain = "local model" if self.local else "Claude"
        return f"{self.detail or 'Starting…'}  ·  {self.elapsed}s  ·  {brain}"

    def same_request(self, text: str) -> bool:
        return " ".join(self.text.lower().split()) == " ".join(text.lower().split())

    @property
    def title(self) -> str:
        t = " ".join(self.text.split())
        return t if len(t) <= 48 else t[:47] + "…"


class TaskUI:
    """Forwards one task's agent callbacks to the app, tagged with the task id."""

    def __init__(self, manager: "TaskManager", task_id: int):
        self.m, self.id = manager, task_id

    def status(self, text: str) -> None:
        task = self.m.tasks.get(self.id)
        if task:
            task.detail = text
        self.m.on_change()

    def note(self, kind: str, text: str) -> None:
        """One line of reasoning or action (think, say, act, error), shown in the panel as it happens."""
        task = self.m.tasks.get(self.id)
        if task is None:
            return
        if task.trace and task.trace[-1][1:] == (kind, text):
            return  # the same line twice in a row adds nothing
        task.trace.append((task.elapsed, kind, text))
        task.trace_total = getattr(task, "trace_total", 0) + 1
        del task.trace[:-200]
        fn = getattr(self.m.app, "note", None)
        if fn:
            fn(task, kind, text)

    def stream(self, delta: str) -> None:
        """A piece of a reply as it's being written (chat mode)."""
        fn = getattr(self.m.app, "stream", None)
        task = self.m.tasks.get(self.id)
        if fn and task:
            fn(task, delta)

    def point(self, x: int, y: int, label: str) -> None:
        self.m.app.point(x, y, f"#{self.id} {label}" if self.m.running_count() > 1 else label)

    def confirm(self, summary: str) -> bool:
        return self.m.app.confirm(self.id, summary)


class TaskManager:
    def __init__(self, settings: Settings, screen, app, desktop: Desktop | None = None, client_factory=None):
        self.settings = settings
        self.screen = screen
        self.app = app  # needs point(x, y, label), confirm(task_id, summary), task_done(task), changed()
        self.desktop = desktop or Desktop()
        self.client_factory = client_factory
        self.tasks: dict[int, Task] = {}
        self._ids = itertools.count(1)
        self._lock = threading.Lock()
        self._last_agent = None
        self.claude_down_until = 0.0
        self.claude_down_reason = ""
        self.memory = MemoryStore()
        self.skills = SkillStore()
        self.chat = ChatAgent(settings, screen, self.desktop, pick_local=self.use_local,
                              claude_failed=self._chat_claude_failed, client_factory=client_factory)

    def _chat_claude_failed(self, e: Exception) -> str | None:
        """Chat mode: Claude failed. A reason means "answer with the local model instead"."""
        if not (self.settings.provider == "auto" and claude_unusable(e)):
            return None
        self.claude_down_until = time.monotonic() + CLAUDE_RETRY_AFTER
        self.claude_down_reason = friendly_error(e)
        return claude_why(e)

    # ------------------------------------------------------------------ queries
    def running(self) -> list[Task]:
        return [t for t in self.tasks.values() if t.status == "running"]

    def running_count(self) -> int:
        return len(self.running())

    def recent(self, n: int = 12) -> list[Task]:
        return sorted(self.tasks.values(), key=lambda t: t.id, reverse=True)[:n]

    def on_change(self) -> None:
        self.app.changed()

    def use_local(self) -> bool:
        """Should a new task run on the local model?"""
        s = self.settings
        if s.demo:
            return False
        if s.provider in ("local", "gemini"):  # Gemini runs in the same loop as the local models
            return True
        if s.provider == "claude":
            return False
        return not get_api_key() or time.monotonic() < self.claude_down_until

    def _new_agent(self, task_id: int, local: bool):
        common = dict(ui=TaskUI(self, task_id), desktop=self.desktop, task_id=task_id,
                      parallel=lambda: self.running_count() > 1)
        if local:
            return LocalAgent(self.settings, self.screen, **common)
        client = self.client_factory() if self.client_factory else None
        return Agent(self.settings, self.screen, client=client, **common)

    # ------------------------------------------------------------------ control
    def submit(self, text: str, fresh: bool = False, attachments: list | None = None,
               skill: Skill | None = None) -> Task | str:
        text = text.strip()
        atts = list(attachments or [])
        if not text and not atts:
            return "Nothing to do."
        if self.settings.mode == "chat":
            return self._submit_chat(text, atts)
        if skill is None:
            try:
                skill = self.skills.match(text)  # "check my inbox" runs the saved skill of that name
            except OSError:
                skill = None
        with self._lock:
            dup = next((t for t in self.running() if t.same_request(text)), None)
            if dup:
                return (f"I'm still working on that ({dup.elapsed}s so far: {dup.detail or 'starting'}). "
                        "I'll answer when it's done. Press Esc twice to stop it.")
            if self.running_count() >= self.settings.max_parallel:
                return (f"{self.settings.max_parallel} tasks are already running. Wait for one to finish "
                        "or stop one first.")
            task_id = next(self._ids)
            local = self.use_local()
            last = self._last_agent
            if (not self.running() and not fresh and last is not None
                    and isinstance(last, LocalAgent) == local):
                agent = last  # follow-up: keep the conversation going
                agent.task_id = task_id
                agent.ui = agent.executor.ui = TaskUI(self, task_id)
            else:
                if not self.running():
                    self.desktop.stop_all.clear()
                agent = self._new_agent(task_id, local)
            task = Task(task_id, text, agent, local=local, attachments=atts)
            if skill is not None:
                task.skill = skill.name
                task.prompt = f"{text}\n\n{skill.guide()}"
            self.tasks[task_id] = task
            # Keep the list short: forget finished tasks beyond the newest 20.
            for old in sorted(self.tasks)[:-20]:
                if self.tasks[old].status != "running":
                    del self.tasks[old]
        threading.Thread(target=self._run, args=(task,), daemon=True, name=f"jarvis-task-{task_id}").start()
        self.on_change()
        return task

    def _submit_chat(self, text: str, atts: list) -> Task | str:
        with self._lock:
            if self.chat.busy or any(t.chat for t in self.running()):
                return "I'm still answering your last message. Press ■ to stop it, or wait a moment."
            task_id = next(self._ids)
            self.chat.task_id = task_id
            self.chat.ui = TaskUI(self, task_id)
            task = Task(task_id, text, self.chat, local=self.use_local(), attachments=atts, chat=True)
            self.tasks[task_id] = task
            for old in sorted(self.tasks)[:-20]:
                if self.tasks[old].status != "running":
                    del self.tasks[old]
        threading.Thread(target=self._run, args=(task,), daemon=True, name=f"jarvis-chat-{task_id}").start()
        self.on_change()
        return task

    def _run(self, task: Task) -> None:
        try:
            if task.chat:
                result = task.agent.run(task.text, attachments=task.attachments)
                task.local = task.agent.last_local
                task.reply = result.text
                task.status = "stopped" if task.agent.stop.is_set() else ("done" if result.ok else "failed")
                raise _ChatDone
            ask = task.prompt or task.text
            try:
                result = (task.agent.run(ask, attachments=task.attachments) if task.attachments
                          else task.agent.run(ask))
            except Exception as e:
                if not (self.settings.provider == "auto" and not task.local and claude_unusable(e)):
                    raise
                # Claude can't be used right now (e.g. out of credits): do it with the local model instead.
                traceback.print_exc()
                first = time.monotonic() >= self.claude_down_until
                self.claude_down_until = time.monotonic() + CLAUDE_RETRY_AFTER
                self.claude_down_reason = friendly_error(e)
                task.agent = self._new_agent(task.id, local=True)
                task.local = True
                self.on_change()
                try:
                    result = task.agent.run(ask)
                except LocalUnavailable as le:
                    raise LocalUnavailable(f"Claude isn't available ({claude_why(e)}), and the local model "
                                           f"couldn't run either. {le}") from le
                if first and not task.agent.stop.is_set():
                    result.text = f"Claude isn't available ({claude_why(e)}), so I used the local model. {result.text}"
            task.reply = result.text
            if task.agent.stop.is_set() or self.desktop.stop_all.is_set():
                task.status = "stopped"
            else:
                task.status = "done" if result.ok else "failed"
        except _ChatDone:
            pass
        except Exception as e:
            traceback.print_exc()
            task.reply = friendly_error(e)
            task.status = "failed"
        self._learn(task)
        task.ended = time.monotonic()
        task.detail = ""
        if not task.chat:
            with self._lock:
                self._last_agent = task.agent
        self.app.task_done(task)
        self.on_change()

    def _learn(self, task: Task) -> None:
        """Take [remember: ...] notes out of the reply and keep them (if memory and learning are on)."""
        task.reply, notes = take_markers(task.reply)
        s = self.settings
        if not notes or not (s.memory_on and s.learn_automatically):
            return
        if task.local and not task.chat:
            return  # a small model's notes in Act mode describe the screen, not lasting facts
        for n in notes:
            m = self.memory.add(n, "learned")
            if m:
                task.learned.append(m.text)

    def last_finished(self) -> Task | None:
        """The newest finished Act task, for "save that as a skill"."""
        done = [t for t in self.tasks.values() if not t.chat and t.status in ("done", "failed") and t.trace]
        return max(done, key=lambda t: t.id) if done else None

    def steer(self, task_id: int, text: str, attachments: list | None = None) -> bool:
        """Give a running task new guidance; it uses it at its next step. False if it isn't running any more."""
        t = self.tasks.get(task_id)
        if not t or t.status != "running" or t.chat:
            return False
        if attachments:
            t.agent.steer(text, attachments)
        else:
            t.agent.steer(text)
        t.detail = "Got your update, using it at the next step…"
        self.on_change()
        return True

    def stop(self, task_id: int) -> None:
        t = self.tasks.get(task_id)
        if t and t.status == "running":
            t.agent.stop.set()

    def stop_all(self) -> None:
        self.desktop.stop_all.set()
        for t in self.running():
            t.agent.stop.set()

    def new_conversation(self) -> None:
        self._last_agent = None
        if not self.chat.busy:
            self.chat.clear()

    def reset_clients(self) -> None:
        self._last_agent = None
        self.chat.reset_client()
        for t in self.tasks.values():
            if t.status != "running":
                t.agent.reset_client()


class _ChatDone(Exception):
    """Internal: a chat message finished (it has its own fallback, so it skips the act-mode one)."""


def claude_unusable(e: Exception) -> bool:
    """Errors that mean Claude can't be used at all right now, rather than a problem with this request."""
    name = type(e).__name__
    msg = str(e).lower()
    if name in ("AuthenticationError", "PermissionDeniedError", "APIConnectionError", "APITimeoutError"):
        return True
    if "no anthropic api key" in msg:
        return True
    return any(w in msg for w in ("credit balance", "billing", "insufficient", "quota", "spend limit"))


def claude_why(e: Exception) -> str:
    msg = str(e).lower()
    if any(w in msg for w in ("credit balance", "billing", "insufficient", "quota", "spend limit")):
        return "out of API credits"
    if type(e).__name__ in ("APIConnectionError", "APITimeoutError"):
        return "no connection"
    if "no anthropic api key" in msg:
        return "no API key"
    return "the key was refused"


def friendly_error(e: Exception) -> str:
    name = type(e).__name__
    msg = str(e)
    if name == "AuthenticationError":
        return "The API key was rejected. Check it in Settings."
    if name == "PermissionDeniedError":
        return "This key can't use that model or computer use. Check your Anthropic account."
    if name == "NotFoundError":
        return "That model isn't available to your key. Pick another model in Settings."
    if name == "RateLimitError":
        return "Anthropic says slow down (rate limit). Try again in a minute, or run fewer tasks at once."
    if name in ("APIConnectionError", "APITimeoutError"):
        return "Couldn't reach Anthropic. Check your internet connection."
    if name == "LocalUnavailable":
        return msg
    if name == "BadRequestError" and "credit balance" in msg.lower():
        return "Your Anthropic account is out of credits. Add some at console.anthropic.com > Billing."
    if name == "BadRequestError":
        return f"The request was rejected: {msg[:300]}"
    return msg or name

def last_step(task: Task, kind: str) -> str:
    """The newest line of one kind in a task's trace: its latest thought ("think"/"say") or action ("act")."""
    kinds = ("think", "say") if kind == "think" else (kind,)
    for _at, k, text in reversed(task.trace):
        if k in kinds:
            return text
    return ""


def callout(task: Task, reasoning: bool = True) -> str:
    """What the bubble by the character says while a task runs: the step's reasoning, then what it's doing."""
    lines = []
    thought = last_step(task, "think") if reasoning else ""
    if thought:
        steps = sum(1 for _a, k, _t in task.trace if k in ("think", "say"))
        lines.append(f"💭 Step {steps}: {thought[:160]}")
    act = last_step(task, "act")
    if act and reasoning:
        lines.append(f"→ {act[:90]}")
    lines.append(f"{task.detail[:70] or 'Starting…'}  ·  {task.elapsed}s")
    return "\n".join(lines)
