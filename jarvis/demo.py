"""A scripted stand-in for Claude: no key, no network. It points at the middle of the screen and says hi."""
from __future__ import annotations

import itertools
from types import SimpleNamespace


class _Messages:
    def __init__(self):
        self._ids = itertools.count(1)

    def create(self, **kwargs):
        messages = kwargs["messages"]
        last = messages[-1]
        answered_tools = any(isinstance(b, dict) and b.get("type") == "tool_result" for b in last["content"])
        if not answered_tools:
            w, h = _screen_size(messages)
            return SimpleNamespace(stop_reason="tool_use", content=[
                {"type": "text", "text": "Demo mode: I'll point at the middle of your screen."},
                {"type": "tool_use", "id": f"demo_{next(self._ids)}", "name": "mouse_move",
                 "toolset_name": "computer", "input": {"coordinate": [w // 2, h // 2]}},
                {"type": "tool_use", "id": f"demo_{next(self._ids)}", "name": "screenshot",
                 "toolset_name": "computer", "input": {}},
            ])
        return SimpleNamespace(stop_reason="end_turn", content=[
            {"type": "text", "text": "That's the middle of your screen. Add an API key in Settings to let me do real work."}])


def _screen_size(messages) -> tuple[int, int]:
    import re

    for m in reversed(messages):
        for b in m["content"] if isinstance(m["content"], list) else []:
            if isinstance(b, dict) and b.get("type") == "text":
                found = re.search(r"(\d+)x(\d+) pixels", b["text"])
                if found:
                    return int(found.group(1)), int(found.group(2))
    return 1280, 800


class DemoClient:
    def __init__(self):
        self.beta = SimpleNamespace(messages=_Messages())
