"""Runs up to eight Jarvis tasks at once. They think in parallel and take turns on the mouse and keyboard."""
from __future__ import annotations

import itertools
import threading
import time
import traceback
from dataclasses import dataclass, field

from .agent import Agent
from .config import Settings
from .desktop import Desktop


@dataclass
class Task:
    id: int
    text: str
    agent: Agent
    status: str = "running"  # running, done, failed, stopped
    detail: str = ""
    reply: str = ""
    started: float = field(default_factory=time.monotonic)
    ended: float = 0.0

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
        self._last_agent: Agent | None = None

    # ------------------------------------------------------------------ queries
    def running(self) -> list[Task]:
        return [t for t in self.tasks.values() if t.status == "running"]

    def running_count(self) -> int:
        return len(self.running())

    def recent(self, n: int = 12) -> list[Task]:
        return sorted(self.tasks.values(), key=lambda t: t.id, reverse=True)[:n]

    def on_change(self) -> None:
        self.app.changed()

    # ------------------------------------------------------------------ control
    def submit(self, text: str, fresh: bool = False) -> Task | str:
        text = text.strip()
        if not text:
            return "Nothing to do."
        with self._lock:
            if self.running_count() >= self.settings.max_parallel:
                return (f"{self.settings.max_parallel} tasks are already running. Wait for one to finish "
                        "or stop one first.")
            task_id = next(self._ids)
            if not self.running() and not fresh and self._last_agent is not None:
                agent = self._last_agent  # follow-up: keep the conversation going
                agent.task_id = task_id
                agent.ui = agent.executor.ui = TaskUI(self, task_id)
            else:
                if not self.running():
                    self.desktop.stop_all.clear()
                client = self.client_factory() if self.client_factory else None
                agent = Agent(self.settings, self.screen, ui=TaskUI(self, task_id), client=client,
                              desktop=self.desktop, task_id=task_id, parallel=lambda: self.running_count() > 1)
            task = Task(task_id, text, agent)
            self.tasks[task_id] = task
            # Keep the list short: forget finished tasks beyond the newest 20.
            for old in sorted(self.tasks)[:-20]:
                if self.tasks[old].status != "running":
                    del self.tasks[old]
        threading.Thread(target=self._run, args=(task,), daemon=True, name=f"jarvis-task-{task_id}").start()
        self.on_change()
        return task

    def _run(self, task: Task) -> None:
        try:
            result = task.agent.run(task.text)
            task.reply = result.text
            if task.agent.stop.is_set() or self.desktop.stop_all.is_set():
                task.status = "stopped"
            else:
                task.status = "done" if result.ok else "failed"
        except Exception as e:
            traceback.print_exc()
            task.reply = friendly_error(e)
            task.status = "failed"
        task.ended = time.monotonic()
        task.detail = ""
        with self._lock:
            self._last_agent = task.agent
        self.app.task_done(task)
        self.on_change()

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

    def reset_clients(self) -> None:
        self._last_agent = None
        for t in self.tasks.values():
            if t.status != "running":
                t.agent.reset_client()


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
    if name == "BadRequestError":
        return f"The request was rejected: {msg[:300]}"
    return msg or name
