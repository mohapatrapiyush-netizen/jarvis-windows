import threading
from types import SimpleNamespace

import pytest
from PIL import Image

from jarvis import agent as agent_mod
from jarvis import inputs
from jarvis.agent import NOT_EXECUTED, Agent, Executor
from jarvis.config import Settings
from jarvis.demo import DemoClient
from jarvis.hotkeys import parse_hotkey
from jarvis.screen import Geometry
from jarvis.voice import end_of_speech


class FakeScreen:
    def __init__(self, w=2880, h=1800, long_edge=1366):
        self.geometry = Geometry.fit(0, 0, w, h, long_edge)
        self.grabs = []

    def grab(self, region=None):
        self.grabs.append(region)
        g = self.geometry
        return Image.new("RGB", (g.shot_width, g.shot_height))


class RecUI:
    def __init__(self, allow=True):
        self.points, self.statuses, self.allow, self.asked = [], [], allow, []

    def status(self, t):
        self.statuses.append(t)

    def point(self, x, y, label):
        self.points.append((x, y, label))

    def confirm(self, summary):
        self.asked.append(summary)
        return self.allow


def test_geometry_scales_hidpi_screen():
    g = Geometry.fit(0, 0, 2880, 1800, 1366)
    assert (g.shot_width, g.shot_height) == (1366, 854)
    assert g.to_screen(683, 427) == (1440, 900)
    assert g.to_screen(5000, -3) == (2878, 0)  # clamped
    assert g.to_shot(1440, 900) == (683, 427)


def test_geometry_never_upscales_and_handles_offset_monitor():
    g = Geometry.fit(-1920, 0, 1280, 720, 1366)
    assert (g.shot_width, g.shot_height) == (1280, 720)
    assert g.to_screen(10, 10) == (-1910, 10)


def test_parse_combo():
    assert inputs.parse_combo("ctrl+s") == [0x11, ord("S")]
    assert inputs.parse_combo("Return") == [0x0D]
    assert inputs.parse_combo("super") == [0x5B]
    assert inputs.parse_combo("alt+Tab") == [0x12, 0x09]
    assert inputs.parse_combo("ctrl+shift+Page_Down") == [0x11, 0x10, 0x22]
    assert inputs.parse_combo("F5") == [0x74]
    with pytest.raises(ValueError):
        inputs.parse_combo("hyperdrive")


def test_click_modifiers_must_be_modifiers():
    assert inputs.modifiers_from_text("ctrl+shift") == [0x11, 0x10]
    assert inputs.modifiers_from_text(None) == []
    with pytest.raises(ValueError):
        inputs.modifiers_from_text("ctrl+a")


def test_hotkey_parse():
    assert parse_hotkey("ctrl+space") == (0x2, 0x20)
    assert parse_hotkey("ctrl+alt+j") == (0x3, ord("J"))


def test_end_of_speech():
    quiet, loud = 0.002, 0.1
    assert end_of_speech([quiet] * 50, 0.03, quiet) == (False, False)
    assert end_of_speech([loud] * 10 + [quiet] * 10, 0.03, quiet) == (True, False)
    assert end_of_speech([loud] * 10 + [quiet] * 40, 0.03, quiet) == (True, True)


def test_settings_roundtrip(tmp_path):
    p = tmp_path / "c.json"
    s = Settings(mode="bogus", effort="high", screenshot_long_edge=99999)
    s.validate()
    assert s.mode == "act" and s.screenshot_long_edge == 1920
    s.save(p)
    assert Settings.load(p).effort == "high"


def test_demo_run_points_at_center_without_clicking():
    screen, ui = FakeScreen(), RecUI()
    a = Agent(Settings(demo=True), screen, ui=ui, client=DemoClient())
    r = a.run("hello")
    assert r.ok and "middle" in r.text
    assert ui.points and ui.points[0][:2] == (1440, 900)
    assert len(screen.grabs) == 2  # the first screenshot plus the one Claude asked for
    roles = [m["role"] for m in a.messages]
    assert roles == ["user", "assistant", "user", "assistant"]
    tr = a.messages[2]["content"]
    assert all(b["toolset_name"] == "computer" for b in tr)
    assert tr[1]["content"][0]["type"] == "image"


class ScriptClient:
    """Returns the scripted responses in order and records each request."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.requests.append(kw)
        return self.responses.pop(0)


def tu(i, name, **inp):
    return {"type": "tool_use", "id": f"t{i}", "name": name, "toolset_name": "computer", "input": inp}


def test_failure_skips_rest_of_batch_and_request_shape(monkeypatch):
    fake_cursor(monkeypatch)
    clicks = []
    monkeypatch.setattr(inputs, "click", lambda *a, **k: clicks.append(a))
    monkeypatch.setattr(inputs, "glide_to", lambda x, y, d=0.12: inputs.move_to(x, y))
    client = ScriptClient([
        SimpleNamespace(stop_reason="tool_use", content=[
            tu(1, "left_click", coordinate=[100, 100]),
            tu(2, "key", text="nonsensekey"),
            tu(3, "type", text="hi"),
        ]),
        SimpleNamespace(stop_reason="end_turn", content=[{"type": "text", "text": "Done it."}]),
    ])
    a = Agent(Settings(), FakeScreen(), ui=RecUI(), client=client)
    r = a.run("click it")
    assert r.text == "Done it." and len(clicks) == 1
    results = a.messages[2]["content"]
    assert results[0].get("is_error") is None
    assert results[1]["is_error"] and "Unknown key" in results[1]["content"]
    assert results[2]["content"] == NOT_EXECUTED
    req = client.requests[0]
    assert req["model"] == "claude-opus-5-5"
    assert req["tools"] == [{"type": "computer_toolset_20260801"}]
    assert req["thinking"] == {"type": "adaptive", "display": "summarized"} and req["output_config"] == {"effort": "medium"}
    assert req["fallbacks"] == "default"
    assert "speed" not in req


def test_point_mode_blocks_clicks():
    client = ScriptClient([
        SimpleNamespace(stop_reason="tool_use", content=[tu(1, "left_click", coordinate=[1, 1])]),
        SimpleNamespace(stop_reason="end_turn", content=[{"type": "text", "text": "It's there."}]),
    ])
    a = Agent(Settings(mode="point"), FakeScreen(), ui=RecUI(), client=client)
    a.run("where is wifi")
    res = a.messages[2]["content"][0]
    assert res["is_error"] and "Point mode" in res["content"]
    assert "Point mode is on" in client.requests[0]["system"]


def test_confirm_mode_declined_runs_nothing(monkeypatch):
    called = []
    monkeypatch.setattr(inputs, "type_text", lambda *a, **k: called.append(a))
    client = ScriptClient([
        SimpleNamespace(stop_reason="tool_use", content=[tu(1, "type", text="hello")]),
        SimpleNamespace(stop_reason="end_turn", content=[{"type": "text", "text": "OK, I won't."}]),
    ])
    ui = RecUI(allow=False)
    a = Agent(Settings(mode="confirm"), FakeScreen(), ui=ui, client=client)
    a.run("type hello")
    assert ui.asked == ['type "hello"'] and not called


def fake_cursor(monkeypatch):
    """A pretend mouse pointer, so tests never move the real one."""
    pos = [0, 0]
    monkeypatch.setattr(inputs, "move_to", lambda x, y: pos.__setitem__(slice(None), [int(x), int(y)]))
    monkeypatch.setattr(inputs, "cursor_pos", lambda: tuple(pos))
    return pos


def test_takeover_pauses_then_carries_on(monkeypatch):
    fake_cursor(monkeypatch)
    monkeypatch.setattr(inputs, "glide_to", lambda x, y, d=0.12: inputs.move_to(x, y))
    monkeypatch.setattr(inputs, "click", lambda *a, **k: None)
    monkeypatch.setattr(inputs, "press_combo", lambda *a, **k: None)
    monkeypatch.setattr(agent_mod, "PAUSE_STILL_SECONDS", 0.0)
    monkeypatch.setattr(inputs, "type_text", lambda *a, **k: inputs.move_to(2000, 1500))  # the person grabs the mouse
    client = ScriptClient([
        SimpleNamespace(stop_reason="tool_use", content=[
            tu(1, "left_click", coordinate=[10, 10]), tu(2, "type", text="x"), tu(3, "key", text="Return")]),
        SimpleNamespace(stop_reason="end_turn", content=[{"type": "text", "text": "done"}]),
    ])
    ui = RecUI()
    a = Agent(Settings(share_mouse=False), FakeScreen(), ui=ui, client=client)
    r = a.run("go")
    assert r.ok and r.text == "done"
    assert any(s.startswith("Paused while you use the mouse") for s in ui.statuses)
    assert not a.desktop.stop_all.is_set()


def test_stop_closes_open_calls(monkeypatch):
    fake_cursor(monkeypatch)
    monkeypatch.setattr(inputs, "glide_to", lambda x, y, d=0.12: inputs.move_to(x, y))
    monkeypatch.setattr(inputs, "click", lambda *a, **k: None)
    client = ScriptClient([
        SimpleNamespace(stop_reason="tool_use", content=[
            tu(1, "left_click", coordinate=[10, 10]), tu(2, "type", text="x"), tu(3, "key", text="Return")]),
    ])
    a = Agent(Settings(), FakeScreen(), ui=RecUI(), client=client)
    monkeypatch.setattr(inputs, "type_text", lambda *a_, **k: a.desktop.stop_all.set())  # Esc twice mid-task
    r = a.run("go")
    assert not r.ok and "Stopped" in r.text
    assert a.messages[-1]["role"] == "user"
    assert len(a.messages[-1]["content"]) == 3
    # A follow-up merges into that user turn instead of adding a second one.
    client.responses.append(SimpleNamespace(stop_reason="end_turn", content=[{"type": "text", "text": "ok"}]))
    a.run("carry on")
    assert [m["role"] for m in a.messages] == ["user", "assistant", "user", "assistant"]


def test_refusal_resets_conversation():
    client = ScriptClient([SimpleNamespace(stop_reason="refusal", content=[])])
    a = Agent(Settings(), FakeScreen(), ui=RecUI(), client=client)
    r = a.run("x")
    assert not r.ok and a.messages == []


def test_fast_mode_sets_speed():
    client = ScriptClient([SimpleNamespace(stop_reason="end_turn", content=[{"type": "text", "text": "hi"}])])
    Agent(Settings(fast_mode=True), FakeScreen(), ui=RecUI(), client=client).run("x")
    assert client.requests[0]["speed"] == "fast"


def test_stale_screen_refuses_batch_and_parallel_prompt():
    from jarvis.desktop import Desktop

    d = Desktop()
    client = ScriptClient([
        SimpleNamespace(stop_reason="tool_use", content=[tu(1, "left_click", coordinate=[5, 5])]),
        SimpleNamespace(stop_reason="end_turn", content=[{"type": "text", "text": "ok"}]),
    ])
    a = Agent(Settings(), FakeScreen(), ui=RecUI(), client=client, desktop=d, parallel=lambda: True)
    orig = client._create

    def create(**kw):
        d.version += 5  # another task acted while this one was thinking
        return orig(**kw)

    client.beta.messages.create = create
    a.run("x")
    res = a.messages[2]["content"][0]
    assert res["is_error"] and "another Jarvis task" in res["content"]
    assert "Other Jarvis tasks may be running" in client.requests[0]["system"]


def test_task_manager_runs_tasks_in_parallel():
    import time as _t

    from jarvis.tasks import TaskManager

    class App:
        def __init__(self):
            self.done = []

        def point(self, *a):
            pass

        def confirm(self, *a):
            return True

        def task_done(self, t):
            self.done.append(t.id)

        def changed(self):
            pass

    app = App()
    m = TaskManager(Settings(demo=True, max_parallel=3), FakeScreen(), app, client_factory=DemoClient)
    ids = [m.submit(f"task {i}").id for i in range(3)]
    assert isinstance(m.submit("one too many"), str) or len(app.done) > 0
    for _ in range(100):
        if len(app.done) == 3:
            break
        _t.sleep(0.05)
    assert sorted(app.done) == ids
    assert all(m.tasks[i].status == "done" for i in ids)


def test_persona_and_name_in_prompt():
    from jarvis.agent import build_system

    s = Settings(user_name="Piyush", personality="butler")
    text = build_system(s)
    assert "Address the user as Piyush" in text and "butler" in text


# ---------------------------------------------------------------------- local model
class FakeOllama:
    """Stands in for httpx: returns the queued chat replies and records the requests."""

    def __init__(self, replies):
        self.replies, self.bodies = list(replies), []

    def post(self, url, json=None, timeout=None):
        import copy

        self.bodies.append(copy.deepcopy(json))
        msg = self.replies.pop(0)
        return SimpleNamespace(status_code=200, text="", json=lambda: {"message": msg})


def click_call(x, y):
    return {"function": {"name": "computer_use", "arguments": {"action": "left_click", "coordinate": [x, y]}}}


@pytest.fixture
def no_real_input(monkeypatch):
    """Never move or click the real mouse while testing (these tests also run on Windows)."""
    from jarvis.desktop import Desktop

    clicks = []
    monkeypatch.setattr(inputs, "click", lambda *a, **k: clicks.append(a))
    monkeypatch.setattr(inputs, "glide_to", lambda *a, **k: None)
    monkeypatch.setattr(Desktop, "took_over", lambda self: False)
    return clicks


def test_local_action_mapping():
    from jarvis.local_agent import to_action

    assert to_action({"action": "left_click", "coordinate": [500, 500]}, 1367, 855) == (
        "left_click", {"coordinate": [683, 427]})
    assert to_action({"action": "key", "keys": ["Ctrl", "S"]}, 100, 100) == ("key", {"text": "ctrl+s"})
    assert to_action({"action": "type", "text": "hi"}, 100, 100) == ("type", {"text": "hi"})
    assert to_action({"action": "left_click", "coordinate": [2000, -5]}, 101, 101)[1]["coordinate"] == [100, 0]
    with pytest.raises(ValueError):
        to_action({"action": "fly"}, 100, 100)


def test_local_agent_clicks_then_answers(no_real_input):
    from jarvis.local_agent import LocalAgent

    clicks = no_real_input

    http = FakeOllama([{"content": "", "tool_calls": [click_call(500, 500)]},
                       {"content": "Clicked it."}, {"content": "Clicked the middle."}])
    ui = RecUI()
    a = LocalAgent(Settings(local_model="qwen3-vl:4b-instruct"), FakeScreen(), ui=ui, http=http)
    r = a.run("click the middle")
    assert r.ok and r.text == "Clicked the middle." and r.actions == 1 and len(clicks) == 1
    x, y, _ = ui.points[0]
    assert abs(x - 1440) <= 3 and abs(y - 900) <= 3
    first, second, third = http.bodies
    assert "Is the whole task finished?" in third["messages"][-1]["content"]  # checked once before finishing
    assert first["model"] == "qwen3-vl:4b-instruct" and first["tools"][0]["function"]["name"] == "computer_use"
    assert len(first["messages"][-1]["images"]) == 1
    # only the newest screenshot is kept in the conversation
    assert sum(1 for m in second["messages"] if m.get("images")) == 1


def test_local_point_mode_refuses_clicks(no_real_input):
    from jarvis.local_agent import LocalAgent

    http = FakeOllama([{"content": "", "tool_calls": [click_call(10, 10)]}, {"content": "It's there."}])
    ui = RecUI()
    a = LocalAgent(Settings(mode="point"), FakeScreen(), ui=ui, http=http)
    r = a.run("where is it")
    assert r.actions == 0 and not ui.points
    assert "point mode" in http.bodies[1]["messages"][-2]["content"]


def test_out_of_credits_falls_back_to_local(monkeypatch):
    import time as _t

    from jarvis import tasks as tasks_mod
    from jarvis.local_agent import LocalAgent
    from jarvis.tasks import TaskManager

    class BadRequestError(Exception):
        pass

    class Broke:
        class beta:
            class messages:
                @staticmethod
                def create(**kw):
                    raise BadRequestError("Your credit balance is too low to access the Anthropic API.")

    class FakeLocal(LocalAgent):
        def __init__(self, *a, **kw):
            super().__init__(*a, http=FakeOllama([{"content": "Hello from the local model."}]), **kw)

    monkeypatch.setattr(tasks_mod, "LocalAgent", FakeLocal)
    monkeypatch.setattr(tasks_mod, "get_api_key", lambda: "sk-ant-api-test")

    class App:
        done = []

        def point(self, *a):
            pass

        def confirm(self, *a):
            return True

        def task_done(self, t):
            self.done.append(t)

        def changed(self):
            pass

    app = App()
    m = TaskManager(Settings(provider="auto"), FakeScreen(), app, client_factory=Broke)
    assert not m.use_local()
    m.submit("hi")
    for _ in range(100):
        if app.done:
            break
        _t.sleep(0.05)
    t = app.done[0]
    assert t.status == "done" and t.local
    assert "out of API credits" in t.reply and "Hello from the local model." in t.reply
    assert m.use_local()  # Claude is skipped for a while after that


def test_lmstudio_openai_format(no_real_input):
    import copy

    from jarvis.local_agent import LocalAgent

    class FakeOpenAI:
        def __init__(self, replies):
            self.replies, self.bodies, self.urls = list(replies), [], []

        def post(self, url, json=None, timeout=None):
            self.urls.append(url)
            self.bodies.append(copy.deepcopy(json))
            msg = self.replies.pop(0)
            return SimpleNamespace(status_code=200, text="", json=lambda: {"choices": [{"message": msg}]})

    call = {"id": "abc", "type": "function",
            "function": {"name": "computer_use", "arguments": '{"action": "left_click", "coordinate": [500, 500]}'}}
    http = FakeOpenAI([{"content": None, "tool_calls": [call]}, {"content": "Done."}, {"content": "Done it."}])
    a = LocalAgent(Settings(local_backend="lmstudio"), FakeScreen(), ui=RecUI(), http=http)
    r = a.run("click")
    assert r.text == "Done it." and r.actions == 1
    assert http.urls[0] == "http://127.0.0.1:1234/v1/chat/completions"
    first, second, _third = http.bodies
    assert first["model"] == "qwen/qwen3-vl-4b"
    user = first["messages"][1]
    assert user["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    tool = [m for m in second["messages"] if m["role"] == "tool"][0]
    assert tool["tool_call_id"] == "abc" and tool["content"] == "OK"
    asst = [m for m in second["messages"] if m["role"] == "assistant"][0]
    assert isinstance(asst["tool_calls"][0]["function"]["arguments"], str)


def test_same_request_twice_is_not_started_again():
    import time as _t

    from jarvis.tasks import TaskManager

    gate = threading.Event()

    class SlowDemo(DemoClient):
        def __init__(self):
            super().__init__()
            self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._slow))

        def _slow(self, **kw):
            gate.wait(5)
            return DemoClient().beta.messages.create(**kw)

    class App:
        done = []

        def point(self, *a):
            pass

        def confirm(self, *a):
            return True

        def task_done(self, t):
            self.done.append(t)

        def changed(self):
            pass

    m = TaskManager(Settings(demo=True), FakeScreen(), App(), client_factory=SlowDemo)
    t = m.submit("Open  Notepad")
    _t.sleep(0.1)
    again = m.submit("open notepad")
    assert isinstance(again, str) and "still working on that" in again
    assert "Claude" in t.progress and "s  ·" in t.progress
    gate.set()


def test_local_agent_keeps_going_until_finished(no_real_input):
    from jarvis.local_agent import LocalAgent

    http = FakeOllama([{"content": "I will open the Start menu first."},          # says, doesn't do
                       {"content": "", "tool_calls": [click_call(10, 990)]},
                       {"content": "", "tool_calls": [click_call(500, 500)]},
                       {"content": "Opened it."},                                 # checked once more
                       {"content": "Notepad is open."}])
    a = LocalAgent(Settings(), FakeScreen(), ui=RecUI(), http=http)
    r = a.run("open notepad")
    assert r.text == "Notepad is open." and r.actions == 2 and not http.replies
    assert "Do that now with the computer_use tool" in http.bodies[1]["messages"][-1]["content"]


def test_parse_repeat_requests():
    from jarvis.repeat import is_stop_command, parse

    assert parse("every 10 minutes, check my inbox") == ("check my inbox", 600, None)
    assert parse("check my inbox every 10 minutes") == ("check my inbox", 600, None)
    assert parse("repeat 5 times: refresh the page") == ("refresh the page", 0, 5)
    assert parse("take a screenshot over and over") == ("take a screenshot", 0, None)
    assert parse("every hour remind me to drink water") == ("remind me to drink water", 3600, None)
    assert parse("every 2 s click ok")[1] == 10  # never faster than every 10 seconds
    assert parse("press tab twice") is None  # one task, not a repeat
    assert parse("what time is it") is None
    assert is_stop_command("stop repeating") and is_stop_command("Stop all repeats")
    assert not is_stop_command("stop the music")


def test_repeater_runs_back_to_back_then_finishes():
    from jarvis.repeat import Repeater

    started, running = [], set()

    def submit(text):
        started.append(text)
        running.add(len(started))
        return len(started)

    rep = Repeater(submit, lambda tid: tid in running)
    r = rep.add("refresh", 0, 3)
    rep.tick()
    assert started == ["refresh"]
    rep.tick()
    assert len(started) == 1  # waits while the run is in progress
    running.clear()
    rep.tick()
    running.clear()
    rep.tick()
    running.clear()
    notes = rep.tick()
    assert len(started) == 3 and not r.active and "3 runs" in notes[0]


def test_repeater_interval_and_stop():
    import time as _t

    from jarvis.repeat import Repeater

    started = []
    rep = Repeater(lambda text: started.append(text) or len(started), lambda tid: False)
    r = rep.add("check inbox", 600, None)
    rep.tick()
    rep.tick()
    assert len(started) == 1 and r.next_at > _t.monotonic() + 590  # not due again for ten minutes
    assert "next in" in r.status(False)
    assert rep.stop_all() == 1 and not rep.active()


def test_steering_reaches_claude_at_next_step(no_real_input):
    import copy

    class Steered(ScriptClient):
        def _create(self, **kw):
            self.requests.append(copy.deepcopy(kw["messages"]))
            if len(self.requests) == 1:
                agent.steer("use Chrome instead")  # the person types while the model is thinking
            return self.responses.pop(0)

    client = Steered([
        SimpleNamespace(stop_reason="tool_use", content=[tu(1, "left_click", coordinate=[10, 10])]),
        SimpleNamespace(stop_reason="end_turn", content=[{"type": "text", "text": "Opened Chrome."}]),
    ])
    agent = Agent(Settings(), FakeScreen(), ui=RecUI(), client=client)
    r = agent.run("open a browser")
    assert r.text == "Opened Chrome."
    last_user = client.requests[1][-1]
    assert last_user["role"] == "user"
    assert any(b.get("type") == "text" and "use Chrome instead" in b["text"] for b in last_user["content"])
    assert agent.take_steer() == ""  # used once, not repeated


def test_steering_reaches_local_model(no_real_input):
    from jarvis.local_agent import LocalAgent

    http = FakeOllama([{"content": "", "tool_calls": [click_call(500, 500)]}, {"content": "Done."},
                       {"content": "Done, in Chrome."}])
    a = LocalAgent(Settings(), FakeScreen(), ui=RecUI(), http=http)
    a.steer("use Chrome instead")
    a.run("open a browser")
    assert "use Chrome instead" in http.bodies[0]["messages"][-1]["content"]


def test_task_manager_steer_and_stop_words():
    from jarvis.tasks import TaskManager
    from jarvis.tasks import STOP_WORDS

    class App:
        def point(self, *a): pass
        def confirm(self, *a): return True
        def task_done(self, t): pass
        def changed(self): pass

    m = TaskManager(Settings(demo=True), FakeScreen(), App(), client_factory=DemoClient)
    assert m.steer(99, "x") is False  # nothing to steer
    assert "stop" in STOP_WORDS and "cancel" in STOP_WORDS


def test_moving_the_mouse_pauses_then_carries_on(monkeypatch):
    """Nudging the mouse mid-task must not cancel the task (or a repeat): wait until it's still, then go on."""
    from jarvis.desktop import Desktop

    monkeypatch.setattr(agent_mod, "PAUSE_STILL_SECONDS", 0.5)
    monkeypatch.setattr(agent_mod.time, "sleep", lambda s: None)
    clock = [0.0]

    def mono():
        clock[0] += 0.2
        return clock[0]

    monkeypatch.setattr(agent_mod.time, "monotonic", mono)
    path = iter([(100, 100), (300, 300), (500, 500)])
    last = [(500, 500)]
    monkeypatch.setattr(inputs, "cursor_pos", lambda: last.__setitem__(0, next(path, last[0])) or last[0])
    desktop = Desktop()
    desktop.expected_cursor = (10, 10)
    ui = RecUI()
    ex = Executor(FakeScreen(), Settings(share_mouse=False), ui, threading.Event(), desktop)
    ex.check_stop()  # returns instead of raising
    assert not desktop.stop_all.is_set()
    assert desktop.expected_cursor is None
    assert ui.statuses[0].startswith("Paused while you use the mouse")
    assert ui.statuses[-1] == "Carrying on…"

    desktop.expected_cursor = (10, 10)
    desktop.stop_all.set()  # Esc twice still stops it
    with pytest.raises(agent_mod.Stopped):
        ex.check_stop()


def test_parse_loop_phrasings():
    from jarvis.repeat import parse

    assert parse("open notepad in loop") == ("open notepad", 0, None)
    assert parse("loop: refresh the page") == ("refresh the page", 0, None)
    assert parse("refresh the page continuously") == ("refresh the page", 0, None)
    assert parse("looping through the files, open each") is None


class NoteUI(RecUI):
    def __init__(self):
        super().__init__()
        self.notes = []

    def note(self, kind, text):
        self.notes.append((kind, text))


def test_local_reasoning_is_shown(no_real_input):
    from jarvis.local_agent import TOOL, LocalAgent

    assert TOOL["function"]["parameters"]["required"][0] == "reason"
    call = click_call(500, 500)
    call["function"]["arguments"]["reason"] = "I see the Submit button, so I'll click it."
    http = FakeOllama([{"content": "", "tool_calls": [call]}, {"content": "Done."}, {"content": "Submitted."}])
    ui = NoteUI()
    LocalAgent(Settings(), FakeScreen(), ui=ui, http=http).run("submit it")
    kinds = [k for k, _ in ui.notes]
    assert ("think", "I see the Submit button, so I'll click it.") in ui.notes
    assert "act" in kinds and kinds.index("think") < kinds.index("act")


def test_claude_thinking_is_shown(no_real_input):
    client = ScriptClient([
        SimpleNamespace(stop_reason="tool_use", content=[
            {"type": "thinking", "thinking": "The quiz needs the second option.", "signature": "x"},
            {"type": "text", "text": "Picking the second option."},
            tu(1, "left_click", coordinate=[10, 10])]),
        SimpleNamespace(stop_reason="end_turn", content=[{"type": "text", "text": "Done."}]),
    ])
    ui = NoteUI()
    a = Agent(Settings(), FakeScreen(), ui=ui, client=client)
    a.run("pick it")
    assert client.requests[0]["thinking"] == {"type": "adaptive", "display": "summarized"}
    assert ("think", "The quiz needs the second option.") in ui.notes
    assert ("say", "Picking the second option.") in ui.notes
    assert any(k == "act" for k, _ in ui.notes)


def test_task_trace_records_reasoning():
    from jarvis.tasks import TaskUI

    task = SimpleNamespace(trace=[], elapsed=3)
    seen = []
    m = SimpleNamespace(tasks={1: task}, app=SimpleNamespace(note=lambda t, k, x: seen.append((k, x))))
    ui = TaskUI(m, 1)
    ui.note("think", "Looking for the button")
    ui.note("think", "Looking for the button")  # repeats are dropped
    ui.note("act", "Left click")
    assert task.trace == [(3, "think", "Looking for the button"), (3, "act", "Left click")]
    assert seen == [("think", "Looking for the button"), ("act", "Left click")]


def test_panel_size_setting_is_validated():
    s = Settings(panel_size=[900.0, 700])
    s.validate()
    assert s.panel_size == [900, 700]
    s = Settings(panel_size="big")
    s.validate()
    assert s.panel_size == []


def test_list_lmstudio_models():
    from jarvis.local_agent import list_local_models, model_label

    class H:
        def get(self, url, timeout=0):
            if url.endswith("/api/v0/models"):
                d = {"data": [{"id": "google/gemma-4-e4b", "type": "vlm", "state": "not-loaded"},
                              {"id": "qwen/qwen3-vl-4b", "type": "vlm", "state": "loaded"},
                              {"id": "text-embedding-nomic", "type": "embeddings"},
                              {"id": "llama-3", "type": "llm", "state": "not-loaded"}]}
                return SimpleNamespace(status_code=200, json=lambda: d)
            raise AssertionError(url)

    models = list_local_models("lmstudio", "http://127.0.0.1:1234/", http=H())
    assert [m["id"] for m in models] == ["qwen/qwen3-vl-4b", "google/gemma-4-e4b", "llama-3"]
    assert model_label(models[0]) == "qwen/qwen3-vl-4b  (sees the screen, loaded)"
    assert "can't see the screen" in model_label(models[2])


def test_list_models_fallbacks():
    from jarvis.local_agent import list_local_models

    class OldLMStudio:
        def get(self, url, timeout=0):
            if url.endswith("/api/v0/models"):
                return SimpleNamespace(status_code=404, text="no", json=lambda: {})
            return SimpleNamespace(status_code=200, json=lambda: {"data": [{"id": "qwen2.5-vl-7b"}, {"id": "nomic-embed"}]})

    assert [m["id"] for m in list_local_models("lmstudio", "http://x", http=OldLMStudio())] == ["qwen2.5-vl-7b"]

    class Ollama:
        def get(self, url, timeout=0):
            return SimpleNamespace(status_code=200, json=lambda: {"models": [{"name": "gemma4:12b"},
                                                                             {"name": "qwen3-vl:4b-instruct"},
                                                                             {"name": "nomic-embed-text:latest"}]})

        def post(self, url, json=None, timeout=0):
            caps = {"gemma4:12b": ["completion", "vision", "tools"], "qwen3-vl:4b-instruct": ["completion", "vision"]}
            return SimpleNamespace(json=lambda: {"capabilities": caps.get(json["model"], ["embedding"])})

    found = list_local_models("ollama", "http://x", http=Ollama())
    assert [m["id"] for m in found] == ["gemma4:12b", "qwen3-vl:4b-instruct"] and all(m["vision"] for m in found)


def test_every_character_draws_in_every_state():
    from jarvis.characters import CHARACTERS, Mood, draw

    class Canvas:
        def __init__(self):
            self.n = 0

        def __getattr__(self, name):
            assert name.startswith("create_"), name

            def make(*coords, **kw):
                flat = [v for c in coords for v in (c if isinstance(c, list) else [c])]
                assert flat and all(isinstance(v, (int, float)) for v in flat)
                self.n += 1
            return make

    assert draw(Canvas(), "orb", 50, 50, 40, Mood()) is False  # the avatar draws the orb itself
    for cid in CHARACTERS:
        if cid == "orb":
            continue
        for state in ("idle", "listening", "working", "speaking"):
            for t in (0.0, 0.05, 1.3, 7.77):
                c = Canvas()
                assert draw(c, cid, 60, 60, 40, Mood(t=t, state=state, level=0.1)) and c.n > 5


def test_character_setting_is_validated():
    s = Settings(character="owl")
    s.validate()
    assert s.character == "owl"
    s = Settings(character="some franchise hero")
    s.validate()
    assert s.character == "orb"


# ---------------------------------------------------------------------------------------------- attachments
def _office(path, files: dict):
    import zipfile

    with zipfile.ZipFile(path, "w") as z:
        for name, body in files.items():
            z.writestr(name, body)
    return path


W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
S = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
A = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'


def test_attachments_read_office_text_and_pictures(tmp_path):
    from jarvis.attachments import AttachmentError, load

    docx = _office(tmp_path / "Brief.docx", {"word/document.xml":
        f'<w:document {W}><w:body><w:p><w:r><w:t>Hello</w:t></w:r><w:r><w:tab/><w:t>world</w:t></w:r></w:p>'
        f'<w:p><w:r><w:t>Second line</w:t></w:r></w:p></w:body></w:document>'})
    a = load(docx)
    assert a.kind == "text" and a.text == "Hello\tworld\nSecond line"
    assert a.claude_blocks()[0]["source"] == {"type": "text", "media_type": "text/plain", "data": a.text}

    xlsx = _office(tmp_path / "Data.xlsx", {
        "xl/sharedStrings.xml": f'<sst {S}><si><t>Name</t></si><si><t>Ann</t></si></sst>',
        "xl/workbook.xml": f'<workbook {S} xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                           '<sheets><sheet name="People" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                                      '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>',
        "xl/worksheets/sheet1.xml": f'<worksheet {S}><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c>'
                                    '<c r="B1"><v>42</v></c></row><row r="2"><c r="A2" t="s"><v>1</v></c>'
                                    '<c r="C2"><v>7</v></c></row></sheetData></worksheet>'})
    assert load(xlsx).text == "--- sheet: People ---\nName,42\r\nAnn,,7"

    pptx = _office(tmp_path / "Deck.pptx", {
        "ppt/slides/slide2.xml": f'<p:sld xmlns:p="x" {A}><a:p><a:r><a:t>Two</a:t></a:r></a:p></p:sld>',
        "ppt/slides/slide1.xml": f'<p:sld xmlns:p="x" {A}><a:p><a:r><a:t>One</a:t></a:r></a:p></p:sld>'})
    assert load(pptx).text == "--- slide 1 ---\nOne\n\n--- slide 2 ---\nTwo"

    Image.new("RGB", (4000, 1000), "red").save(tmp_path / "wide.jpg")
    pic = load(tmp_path / "wide.jpg")
    assert pic.kind == "image" and pic.extra["width"] == 1568 and pic.media_type == "image/jpeg"
    assert pic.claude_blocks()[0]["type"] == "image"

    (tmp_path / "notes.md").write_text("# hi", encoding="utf-8")
    assert load(tmp_path / "notes.md").text == "# hi"
    (tmp_path / "blob.bin").write_bytes(b"\x00\x01\x02")
    with pytest.raises(AttachmentError):
        load(tmp_path / "blob.bin")


def test_attachments_pdf(tmp_path):
    pypdf = pytest.importorskip("pypdf")
    from jarvis.attachments import load

    w = pypdf.PdfWriter()
    w.add_blank_page(200, 200)
    with open(tmp_path / "a.pdf", "wb") as f:
        w.write(f)
    a = load(tmp_path / "a.pdf")
    assert a.kind == "pdf" and a.pages == 1
    assert a.claude_blocks()[0]["source"]["media_type"] == "application/pdf"


def _pic(name="p.png"):
    from jarvis.attachments import from_image

    return from_image(Image.new("RGBA", (10, 10)), name)


def _doc(name="n.txt", text="the secret word is kiwi"):
    from jarvis.attachments import Attachment

    return Attachment(name, "text", text=text)


def test_claude_act_agent_sends_attachments(no_real_input):
    client = ScriptClient([SimpleNamespace(stop_reason="end_turn", content=[{"type": "text", "text": "ok"}])])
    a = Agent(Settings(), FakeScreen(), ui=RecUI(), client=client)
    a.run("use these", attachments=[_pic(), _doc()])
    content = client.requests[0]["messages"][0]["content"]
    assert content[0]["type"] == "image" and content[1]["type"] == "document"
    assert content[2]["text"].startswith("The user attached: p.png, n.txt.") and content[2]["text"].endswith("use these")


def test_local_act_agent_keeps_attached_pictures(no_real_input):
    from jarvis.local_agent import LocalAgent

    http = FakeOllama([{"content": "", "tool_calls": [click_call(500, 500)]}, {"content": "Done."},
                       {"content": "Done."}])
    LocalAgent(Settings(), FakeScreen(), ui=RecUI(), http=http).run("use it", attachments=[_pic(), _doc()])
    first, second = http.bodies[0], http.bodies[1]
    m0 = first["messages"][1]
    assert "kiwi" in m0["content"] and len(m0["images"]) == 2 and "attached_images" not in m0
    # after a step the old screenshot is dropped but the attached picture stays
    assert len(second["messages"][1]["images"]) == 1


# ---------------------------------------------------------------------------------------------- chat mode
class StreamClient:
    """A fake Anthropic client whose beta.messages.stream yields events."""

    def __init__(self, replies):
        self.replies, self.requests = list(replies), []
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **kw):
        self.requests.append(kw)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        client = self

        class Ctx:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def __iter__(self):
                yield SimpleNamespace(type="content_block_delta",
                                      delta=SimpleNamespace(type="thinking_delta", thinking="Pondering."))
                yield SimpleNamespace(type="content_block_stop")
                for piece in reply:
                    yield SimpleNamespace(type="content_block_delta",
                                          delta=SimpleNamespace(type="text_delta", text=piece))

            def get_final_message(self):
                return SimpleNamespace(stop_reason="end_turn", content=[])

        return Ctx()


class StreamUI(RecUI):
    def __init__(self):
        super().__init__()
        self.pieces, self.notes = [], []

    def stream(self, d):
        self.pieces.append(d)

    def note(self, k, t):
        self.notes.append((k, t))


def _chat(monkeypatch, tmp_path, client=None, http=None, local=False, fallback=None):
    from jarvis import chat_agent

    monkeypatch.setattr(chat_agent, "chats_dir", lambda: tmp_path)
    c = chat_agent.ChatAgent(Settings(mode="chat"), FakeScreen(), None, pick_local=lambda: local,
                             claude_failed=lambda e: fallback, client_factory=(lambda: client) if client else None,
                             http=http)
    c.ui = StreamUI()
    return c


def test_chat_streams_and_remembers(monkeypatch, tmp_path):
    from jarvis.chat_agent import recent_chats

    client = StreamClient([["Hel", "lo **there**"], ["Kiwi."]])
    c = _chat(monkeypatch, tmp_path, client=client)
    r = c.run("hi", attachments=[_doc()])
    assert r.text == "Hello **there**" and c.ui.pieces == ["Hel", "lo **there**"]
    assert ("think", "Pondering.") in c.ui.notes
    req = client.requests[0]
    assert "tools" not in req and req["thinking"]["display"] == "summarized"
    assert req["messages"][0]["content"][0]["type"] == "document"
    c.run("what was the word?")
    msgs = client.requests[1]["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant", "user"]  # the whole chat goes each time
    assert msgs[1]["content"][0]["text"] == "Hello **there**"
    # saved, and can be reopened (names of attachments only)
    (cid, title), = recent_chats()
    assert title == "hi"
    c2 = _chat(monkeypatch, tmp_path)
    c2.load(cid)
    assert [t.role for t in c2.turns] == ["user", "assistant", "user", "assistant"] and c2.turns[0].files == ["n.txt"]


class FakeStreamHttp:
    def __init__(self, lines):
        self.lines, self.bodies = lines, []

    def stream(self, method, url, body=None, timeout=0):
        self.bodies.append((url, body))
        yield from self.lines


def test_chat_local_lmstudio_stream_and_fallback(monkeypatch, tmp_path):
    lines = ['data: {"choices":[{"delta":{"content":"Hi "}}]}\n', "\n",
             'data: {"choices":[{"delta":{"content":"there"}}]}\n', "data: [DONE]\n"]
    http = FakeStreamHttp(lines)
    client = StreamClient([RuntimeError("Your credit balance is too low")])
    c = _chat(monkeypatch, tmp_path, client=client, http=http, fallback="out of API credits")
    c.settings.local_backend = "lmstudio"
    r = c.run("hello", attachments=[_pic()])
    assert r.text.startswith("(Claude isn't available (out of API credits)") and r.text.endswith("Hi there")
    url, body = http.bodies[0]
    assert url.endswith("/v1/chat/completions") and body["stream"] is True and "tools" not in body
    user = body["messages"][-1]
    assert user["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")
    assert c.turns[-1].text == "Hi there"


def test_chat_error_keeps_history_valid(monkeypatch, tmp_path):
    c = _chat(monkeypatch, tmp_path, client=StreamClient([RuntimeError("boom")]))
    with pytest.raises(RuntimeError):
        c.run("hi")
    assert c.turns == []


def test_task_manager_routes_chat_mode(monkeypatch, tmp_path):
    from jarvis import chat_agent
    from jarvis.tasks import TaskManager

    monkeypatch.setattr(chat_agent, "chats_dir", lambda: tmp_path)
    done = []
    app = SimpleNamespace(point=lambda *a: None, confirm=lambda *a: True, changed=lambda: None,
                          task_done=lambda t: done.append(t), stream=lambda t, d: None)
    client = StreamClient([["One"], ["Two"]])
    tm = TaskManager(Settings(mode="chat", provider="claude"), FakeScreen(), app, client_factory=lambda: client)
    monkeypatch.setattr("jarvis.tasks.get_api_key", lambda: "sk-ant-api-test")
    t = tm.submit("first", attachments=[_doc()])
    for _ in range(100):
        if done:
            break
        threading.Event().wait(0.02)
    assert t.chat and done[0].reply == "One" and done[0].status == "done"
    assert not tm.steer(t.id, "x")
    tm.submit("second")
    for _ in range(100):
        if len(done) > 1:
            break
        threading.Event().wait(0.02)
    assert done[1].reply == "Two" and len(tm.chat.turns) == 4
    tm.new_conversation()
    assert tm.chat.turns == []


def test_richtext_segments_and_plain():
    from jarvis.richtext import plain, segments

    segs = segments("## Plan\n- **Bold** item\n```\ncode\n```\nUse `x`.")
    assert ("Plan", ("j", "h")) in segs and ("Bold", ("j", "bullet0", "b")) in segs
    assert ("code\n", ("j", "codeblock")) in segs and ("x", ("j", "code")) in segs
    assert plain("**Hi** there\n- one") == "Hi there\none"


# ---------------------------------------------------------------- v0.9: sharing the PC, steps with each task
def test_borrow_clicks_then_puts_the_pointer_back(monkeypatch):
    pos = fake_cursor(monkeypatch)
    pos[:] = [5, 6]
    seen = []
    inputs.borrow(400, 300, lambda: seen.append(inputs.cursor_pos()))
    assert seen == [(400, 300)] and inputs.cursor_pos() == (5, 6)


def test_borrow_waits_while_you_hold_a_button(monkeypatch):
    monkeypatch.setattr(inputs, "key_state", lambda vk: vk == 0x01)
    with pytest.raises(inputs.Busy):
        inputs.borrow(1, 1, lambda: None, wait=0.1)


def test_sharing_mode_never_takes_the_mouse(monkeypatch):
    from jarvis import desktop

    pos = fake_cursor(monkeypatch)
    pos[:] = [7, 7]
    clicks, glides = [], []
    monkeypatch.setattr(inputs, "click", lambda *a, **k: clicks.append(inputs.cursor_pos()))
    monkeypatch.setattr(inputs, "glide_to", lambda *a, **k: glides.append(a))
    monkeypatch.setattr(inputs, "type_text", lambda *a, **k: None)
    monkeypatch.setattr(desktop, "window_at", lambda x, y: 42)
    fronts = []
    monkeypatch.setattr(desktop, "bring_to_front", lambda h: fronts.append(h))
    monkeypatch.setattr(agent_mod, "bring_to_front", lambda h: fronts.append(h))
    monkeypatch.setattr(desktop, "foreground_window", lambda: 99)  # you're working in another window
    monkeypatch.setattr(desktop, "is_window", lambda h: True)
    monkeypatch.setattr(inputs, "idle_ms", lambda: 100)  # ...and using it right now
    monkeypatch.setattr(agent_mod, "TYPING_PAUSE_MS", 0)
    s = Settings()
    assert s.share_mouse
    ex = Executor(FakeScreen(), s, RecUI(), threading.Event())
    ex.run("left_click", {"coordinate": [100, 100]})
    assert len(clicks) == 1 and clicks[0] != (7, 7)  # clicked at the target...
    assert inputs.cursor_pos() == (7, 7) and not glides  # ...and your pointer is back where you left it
    assert ex.target_window == 42 and fronts == [99]  # your window gets the keyboard back
    fronts.clear()
    ex.run("type", {"text": "hi"})
    assert fronts == [42, 99]  # typed into Jarvis's window, then handed it back to you


def test_callout_shows_the_step_reasoning():
    from jarvis.tasks import callout, last_step
    from jarvis.tasks import Task

    t = Task(1, "find the weather", agent=None, detail="Clicking…")
    t.trace = [(1, "think", "I need a browser"), (2, "act", "Click at (10, 10)"), (3, "think", "Now search")]
    assert last_step(t, "think") == "Now search" and last_step(t, "act") == "Click at (10, 10)"
    text = callout(t)
    assert "Step 2: Now search" in text and "→ Click at (10, 10)" in text
    assert "Step" not in callout(t, reasoning=False)


def test_trace_total_counts_past_the_cap():
    from jarvis.tasks import Task, TaskUI

    class M:
        app = None

    t = Task(1, "x", agent=None)
    m = M()
    m.tasks = {1: t}
    ui = TaskUI(m, 1)
    for i in range(205):
        ui.note("act", f"step {i}")
    assert len(t.trace) == 200 and t.trace_total == 205


def test_warns_once_when_lm_studio_has_extra_models_loaded(monkeypatch):
    from jarvis import local_agent as la

    monkeypatch.setattr(la, "_WARNED_CROWDED", False)
    monkeypatch.setattr(la, "list_local_models", lambda *a, **k: [
        {"id": "qwen/qwen3-vl-4b", "loaded": True}, {"id": "qwen/qwen4-35b-a3b", "loaded": True},
        {"id": "google/gemma-4-e4b", "loaded": False}])
    a = la.LocalAgent(Settings(local_backend="lmstudio"), FakeScreen(), ui=RecUI(), http=object())
    note = a.crowded_note()
    assert "qwen/qwen4-35b-a3b" in note and "gemma" not in note
    assert a.crowded_note() == ""  # once is enough


def test_local_screenshots_are_small_jpegs():
    import base64 as b64

    from jarvis.local_agent import LocalAgent

    a = LocalAgent(Settings(local_screenshot=640), FakeScreen(), ui=RecUI(), http=object())
    data, _w, _h = a._shot()
    img = Image.open(__import__("io").BytesIO(b64.b64decode(data)))
    assert img.format == "JPEG" and max(img.size) == 640


# ---------------------------------------------------------------- v0.10: memory, skills, auto compaction
def test_memory_store_add_forget_and_secrets():
    from jarvis.memory import MemoryStore, command

    m = MemoryStore()
    assert m.add("I use Chrome for work.") and m.add("my bank PIN is 1234") is None
    assert m.add("i use chrome for work") is None  # no duplicates
    m.add("The printer is called HP Office")
    assert "Chrome for work" in m.prompt() and "PIN" not in m.prompt()
    assert [x.text for x in m.forget("chrome")] == ["I use Chrome for work"]
    assert [x.text for x in MemoryStore().items] == ["The printer is called HP Office"]  # saved to disk
    assert command("remember that my manager is Asha") == ("remember", "my manager is Asha")
    assert command("remember to call mum") is None and command("open notepad") is None


def test_learned_notes_are_taken_out_of_the_reply():
    from jarvis.tasks import Task, TaskManager

    tm = TaskManager(Settings(), FakeScreen(), app=SimpleNamespace(changed=lambda: None, task_done=lambda t: None))
    t = Task(1, "x", agent=None, reply="Opened Outlook.\n[remember: Outlook is pinned to the taskbar]")
    tm._learn(t)
    assert t.reply == "Opened Outlook." and t.learned == ["Outlook is pinned to the taskbar"]
    assert "Outlook is pinned" in tm.memory.prompt()
    off = TaskManager(Settings(learn_automatically=False), FakeScreen(), app=None)
    t2 = Task(2, "x", agent=None, reply="Done [remember: something else]")
    off._learn(t2)
    assert t2.reply == "Done" and not t2.learned


def test_memory_goes_into_every_system_prompt():
    from jarvis.agent import build_system
    from jarvis.memory import MemoryStore

    MemoryStore().add("The user's name for the work laptop is Yogi")
    assert "Yogi" in build_system(Settings()) and "[remember:" in build_system(Settings())
    assert "Yogi" not in build_system(Settings(memory_on=False))


def test_skill_saved_from_a_task_and_reused_by_name():
    from jarvis.skills import SkillStore, command, from_task
    from jarvis.tasks import TaskManager

    trace = [(1, "think", "Outlook is closed, open it from Start"), (2, "act", "Press win"),
             (3, "act", 'Type "outlook"'), (4, "think", "Inbox is open"), (5, "act", "Click at (10, 10)")]
    store = SkillStore()
    store.save(from_task("check my inbox", "check my email please", trace))
    sk = store.find("Check My Inbox")
    assert sk and "1. Outlook is closed" in sk.steps and "- Press win" in sk.steps
    assert store.match("can you check my inbox now").name == "check my inbox"
    assert command("save that as a skill called check my inbox") == ("save", "check my inbox", "")
    assert command("use the inbox skill") == ("use", "inbox", "")

    class Rec:
        def __init__(self):
            self.asked = []
            self.stop = threading.Event()

        def run(self, text, attachments=None):
            self.asked.append(text)
            return agent_mod.Result("ok")

    rec = Rec()
    tm = TaskManager(Settings(provider="claude"), FakeScreen(),
                     app=SimpleNamespace(changed=lambda: None, task_done=lambda t: None))
    tm._new_agent = lambda tid, local: rec
    task = tm.submit("check my inbox")
    for _ in range(100):
        if task.status != "running":
            break
        __import__("time").sleep(0.02)
    assert task.skill == "check my inbox" and "These steps worked before" in rec.asked[0]
    assert store.delete("check my inbox") and store.find("check my inbox") is None


def test_local_agent_compacts_long_tasks():
    from jarvis import local_agent as la

    a = la.LocalAgent(Settings(), FakeScreen(), ui=RecUI(), http=object())
    a.messages = [{"role": "user", "content": "do the long thing", "images": ["s0"]}]
    for i in range(20):
        call = {"id": f"c{i}", "function": {"name": "computer_use", "arguments": json_dumps(
            {"action": "left_click", "reason": f"step {i}", "coordinate": [1, 1]})}}
        a.messages += [{"role": "assistant", "content": "", "tool_calls": [call]},
                       {"role": "tool", "tool_call_id": f"c{i}", "content": "OK"},
                       {"role": "user", "content": "Here is the screen now.", "images": [f"s{i + 1}"]}]
    assert a.compact()
    roles = [m["role"] for m in a.messages]
    assert roles[0] == "user" and roles[1] == "assistant" and len(a.messages) <= 9
    head = a.messages[0]["content"]
    assert head.startswith("do the long thing") and "step 0 -> left_click" in head and a.messages[0]["images"]
    assert all(roles[i] != roles[i + 1] or roles[i] == "tool" for i in range(len(roles) - 1) if roles[i] != "assistant")
    # compacting again keeps one summary, not two
    for i in range(20, 30):
        call = {"id": f"c{i}", "function": {"name": "computer_use", "arguments": json_dumps(
            {"action": "type", "reason": f"step {i}", "text": "x"})}}
        a.messages += [{"role": "assistant", "content": "", "tool_calls": [call]},
                       {"role": "tool", "tool_call_id": f"c{i}", "content": "OK"},
                       {"role": "user", "content": "Here is the screen now.", "images": ["s"]}]
    assert a.compact()
    assert a.messages[0]["content"].count("Summary of the earlier steps") == 1


def json_dumps(x):
    import json

    return json.dumps(x)


def test_chat_compacts_older_turns(monkeypatch):
    from jarvis import chat_agent as ca

    monkeypatch.setitem(ca.COMPACT_CHARS, "local", 100)
    chat = ca.ChatAgent(Settings(), FakeScreen(), None, pick_local=lambda: True, claude_failed=lambda e: None)
    chat.last_local = True
    for i in range(12):
        chat.turns += [ca.Turn("user", f"question {i} " + "x" * 20), ca.Turn("assistant", f"answer {i}")]
    monkeypatch.setattr(chat, "_summarise_local", lambda convo: "User asked twelve questions about x.")
    started = []
    monkeypatch.setattr(ca.threading, "Thread", lambda target, args, **k: SimpleNamespace(
        start=lambda: (started.append(1), target(*args))))
    chat.compact_later()
    assert started and chat.summary == "User asked twelve questions about x."
    assert chat.live_turns()[0].role == "user" and len(chat.live_turns()) <= ca.KEEP_TURNS
    assert "twelve questions" in chat.system()


def test_claude_requests_ask_for_compaction():
    client = ScriptClient([SimpleNamespace(stop_reason="end_turn", content=[{"type": "text", "text": "hi"}])])
    a = Agent(Settings(), FakeScreen(), ui=RecUI(), client=client)
    a.run("hello")
    req = client.requests[0]
    assert "compact-2026-01-12" in req["betas"] and req["context_management"]["edits"][0]["type"] == "compact_20260112"


def test_long_prompt_is_one_request_and_dashes_split():
    from jarvis.repeat import parse_request, split_requests

    long = "Open the quiz in Chrome\nRead each question carefully\nClick the right answer twice if needed\nThen submit"
    assert split_requests(long) == [long]
    assert parse_request(long) is None  # "twice" deep in the prompt doesn't make it a repeat
    assert split_requests("open notepad\n---\ncheck my inbox\n  ===  \n\n") == ["open notepad", "check my inbox"]
    assert parse_request("repeat 3 times:\nopen the page\nclick next") == ("open the page\nclick next", 0, 3)
    assert parse_request("every 10 minutes check my inbox\nand reply to Asha") == (
        "check my inbox\nand reply to Asha", 600, None)
    assert parse_request("repeat 5 times: refresh the page") == ("refresh the page", 0, 5)


def test_stuck_local_model_is_retried_then_reported_honestly(no_real_input):
    import urllib.error

    import pytest

    from jarvis.local_agent import STEP_MAX_TOKENS, STEP_TIMEOUT, LocalAgent, LocalUnavailable

    class Server:
        def __init__(self, script):
            self.script, self.bodies = list(script), []

        def post(self, url, json=None, timeout=None):
            self.bodies.append((json, timeout))
            what = self.script.pop(0)
            if what == "timeout":
                raise urllib.error.URLError(TimeoutError("timed out"))
            if what == "refused":
                raise urllib.error.URLError(ConnectionRefusedError(10061, "refused"))
            if what == "loop":
                choice = {"message": {"content": "", "reasoning_content": "vault " * 50}, "finish_reason": "length"}
            else:
                choice = {"message": {"content": what}, "finish_reason": "stop"}
            return SimpleNamespace(status_code=200, text="", json=lambda: {"choices": [choice]})

    class NoteUI(RecUI):
        events: list

        def note(self, kind, text):
            self.events.append((kind, text))

    def agent(script):
        ui = NoteUI()
        ui.events = []
        a = LocalAgent(Settings(local_backend="lmstudio"), FakeScreen(), ui=ui, http=Server(script))
        a.messages = [{"role": "user", "content": "go"}]
        return a, ui

    a, ui = agent(["loop", "All done."])  # a looping step is cut off, retried once, and the retry works
    assert a.chat()["content"] == "All done."
    (first, t1), (second, _t2) = a._http.bodies
    assert first["max_tokens"] == STEP_MAX_TOKENS and t1 == STEP_TIMEOUT and first["temperature"] == 0.2
    assert second["temperature"] > first["temperature"] and second["frequency_penalty"] > 0
    assert any("trying that step again" in str(e) for e in ui.events)

    a, _ = agent(["timeout", "timeout"])  # slow twice: says stuck, not "couldn't reach"
    with pytest.raises(LocalUnavailable) as e:
        a.chat()
    assert "got stuck" in str(e.value) and "Couldn't reach" not in str(e.value)

    a, _ = agent(["refused"])  # a stopped server is still reported as one, without a retry
    with pytest.raises(LocalUnavailable) as e:
        a.chat()
    assert "Couldn't reach LM Studio" in str(e.value) and len(a._http.bodies) == 1


def test_local_model_clicking_the_same_spot_is_told_then_stopped(no_real_input):
    import copy

    from jarvis.local_agent import SAME_ACTION_STOP, LocalAgent

    call = {"type": "function", "function": {"name": "computer_use", "arguments":
            '{"reason": "pick the answer", "action": "left_click", "coordinate": [437, 392]}'}}

    class SameClick:
        def __init__(self):
            self.bodies = []

        def post(self, url, json=None, timeout=None):
            self.bodies.append(copy.deepcopy(json))
            return SimpleNamespace(status_code=200, text="", json=lambda: {
                "choices": [{"message": {"content": "", "tool_calls": [dict(call)]}, "finish_reason": "tool_calls"}]})

    http = SameClick()
    a = LocalAgent(Settings(local_backend="lmstudio"), FakeScreen(), ui=RecUI(), http=http)
    r = a.run("do the quiz")
    assert not r.ok and "same thing" in r.text and len(http.bodies) == SAME_ACTION_STOP
    texts = [m["content"] if isinstance(m["content"], str) else m["content"][0]["text"]
             for m in http.bodies[-1]["messages"] if m["role"] == "user"]
    assert any("Do something DIFFERENT" in t and "Submit" in t for t in texts)


def test_local_act_tasks_do_not_learn_screen_state():
    from jarvis.agent import memory_block
    from jarvis.memory import REMEMBER_RULE

    s = Settings(memory_on=True, learn_automatically=True)
    assert REMEMBER_RULE in memory_block(s) and REMEMBER_RULE not in memory_block(s, learn=False)


def test_replay_of_the_quiz_loop_from_his_log(no_real_input):
    """Dec 24 log: 3 identical clicks, Enter, "section complete", then "not yet finished, I need to click Next"
    as plain text again and again. Jarvis must make it act (tool_choice required), not end on that sentence."""
    import copy

    from jarvis.local_agent import LocalAgent

    def click(x, y):
        return {"content": "", "tool_calls": [{"type": "function", "function": {"name": "computer_use",
                "arguments": f'{{"reason": "pick it", "action": "left_click", "coordinate": [{x}, {y}]}}'}}]}

    enter = {"content": "", "tool_calls": [{"type": "function", "function": {"name": "computer_use",
             "arguments": '{"reason": "submit", "action": "key", "keys": ["enter"]}'}}]}
    not_yet = {"content": 'The task is not yet finished. I need to proceed to the next section by clicking the '
                          '"Next" button.'}

    class Replay:
        def __init__(self, replies):
            self.replies, self.bodies = list(replies), []

        def post(self, url, json=None, timeout=None):
            self.bodies.append(copy.deepcopy(json))
            msg = self.replies.pop(0) if self.replies else {"content": "All sections are done."}
            if json.get("tool_choice") == "required" and not msg.get("tool_calls"):
                msg = click(483, 810)  # forced to use the tool, it clicks Next
            return SimpleNamespace(status_code=200, text="",
                                   json=lambda: {"choices": [{"message": msg, "finish_reason": "stop"}]})

    http = Replay([click(370, 400), click(370, 400), click(370, 400), enter,
                   {"content": "The course section is complete. No further actions are needed."},
                   not_yet, not_yet, not_yet])
    a = LocalAgent(Settings(local_backend="lmstudio"), FakeScreen(), ui=RecUI(), http=http)
    r = a.run("Work through the course")
    forced = [b for b in http.bodies if b.get("tool_choice") == "required"]
    assert forced, "a 'not finished, I need to click Next' reply must lead to a forced tool call"
    assert r.actions >= 5 and r.text == "All sections are done."
    assert "call the tool" in str(forced[0]["messages"][-1]["content"])


def test_fastflowlm_backend_uses_openai_api_and_lists_npu_models(no_real_input):
    import copy

    from jarvis.local_agent import LocalAgent, list_local_models

    s = Settings(local_backend="fastflowlm")
    s.validate()
    assert s.local_target() == ("fastflowlm", "http://127.0.0.1:52625", "qwen3vl-it:4b")

    class Flm:
        def __init__(self):
            self.urls, self.bodies = [], []

        def get(self, url, timeout=0):
            return SimpleNamespace(status_code=200, json=lambda: {"data": [
                {"id": "qwen3vl-it:4b", "installed": True, "capabilities": ["completion", "tools", "vision"]},
                {"id": "qwen3vl-flash:4b", "installed": True, "capabilities": ["completion", "vision"]},
                {"id": "gemma3:4b", "installed": False, "capabilities": ["completion", "vision"]},
                {"id": "embed-gemma:300m", "installed": True, "capabilities": ["embedding"]}]})

        def post(self, url, json=None, timeout=None):
            self.urls.append(url)
            self.bodies.append(copy.deepcopy(json))
            return SimpleNamespace(status_code=200, text="", json=lambda: {
                "choices": [{"message": {"content": "Done."}, "finish_reason": "stop"}]})

    found = list_local_models("fastflowlm", "http://x", http=Flm())
    assert [m["id"] for m in found] == ["qwen3vl-it:4b", "qwen3vl-flash:4b"] and found[0]["tools"]
    http = Flm()
    a = LocalAgent(s, FakeScreen(), ui=RecUI(), http=http)
    a.messages = [{"role": "user", "content": "hi"}]
    assert a.chat()["content"] == "Done."
    assert http.urls[0] == "http://127.0.0.1:52625/v1/chat/completions"
    assert http.bodies[0]["model"] == "qwen3vl-it:4b"


def test_gemini_is_picked_only_on_purpose_and_errors_are_plain(no_real_input, monkeypatch):
    import copy

    import pytest

    from jarvis import local_agent as la
    from jarvis.config import GEMINI_URL
    from jarvis.local_agent import LocalAgent, LocalUnavailable, chat_url, gemini_error

    auto = Settings(provider="auto", local_backend="lmstudio")
    assert auto.local_target()[0] == "lmstudio"  # the fallback stays on this PC
    g = Settings(provider="gemini")
    g.validate()
    assert g.provider == "gemini" and g.local_target() == ("gemini", GEMINI_URL, "gemini-3.8-flash")
    assert chat_url("gemini", GEMINI_URL) == GEMINI_URL + "/chat/completions"
    assert chat_url("lmstudio", "http://127.0.0.1:1234/") == "http://127.0.0.1:1234/v1/chat/completions"

    monkeypatch.setattr("jarvis.config.get_gemini_key", lambda: None)
    with pytest.raises(LocalUnavailable, match="Gemini API key"):
        la.http_for("gemini")
    monkeypatch.setattr("jarvis.config.get_gemini_key", lambda: "AIzaTEST")
    assert la.http_for("gemini").headers == {"Authorization": "Bearer AIzaTEST"}

    assert "per-minute limit" in gemini_error(429, '{"error": {"status": "RESOURCE_EXHAUSTED"}}')
    assert "refused the Gemini API key" in gemini_error(400, "API key not valid. Please pass a valid API key.")

    class Google:
        def __init__(self, status=200):
            self.status, self.bodies, self.urls = status, [], []

        def post(self, url, json=None, timeout=None):
            self.urls.append(url)
            self.bodies.append(copy.deepcopy(json))
            if self.status != 200:
                return SimpleNamespace(status_code=self.status, text='{"error":{"status":"RESOURCE_EXHAUSTED"}}',
                                       json=lambda: {})
            return SimpleNamespace(status_code=200, text="", json=lambda: {
                "choices": [{"message": {"content": "Done."}, "finish_reason": "stop"}]})

    http = Google()
    a = LocalAgent(g, FakeScreen(), ui=RecUI(), http=http)
    a.messages = [{"role": "user", "content": "hi"}]
    assert a.chat()["content"] == "Done."
    assert http.urls[0] == GEMINI_URL + "/chat/completions"
    assert http.bodies[0]["model"] == "gemini-3.8-flash" and "frequency_penalty" not in http.bodies[0]

    a = LocalAgent(g, FakeScreen(), ui=RecUI(), http=Google(429))
    a.messages = [{"role": "user", "content": "hi"}]
    with pytest.raises(LocalUnavailable, match="per-minute limit"):
        a.chat()


def test_ui_size_setting_is_validated():
    s = Settings(ui_size_pct=85)
    s.validate()
    assert s.ui_size_pct == 85
    s = Settings(ui_size_pct=63)
    s.validate()
    assert s.ui_size_pct == 100


def test_close_warns_only_when_something_runs(monkeypatch):
    from types import SimpleNamespace
    pytest.importorskip("tkinter")
    from tkinter import messagebox
    from jarvis import ui

    asked, quit_calls = [], []
    app = SimpleNamespace(tasks=SimpleNamespace(tasks={}), repeater=SimpleNamespace(active=lambda: []),
                          panel=None, root=None, quit=lambda: quit_calls.append(1))
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: asked.append(a[1]) or False)
    ui.JarvisApp.close_requested(app)
    assert quit_calls == [1] and asked == []
    app.tasks.tasks = {1: SimpleNamespace(status="running", chat=False)}
    ui.JarvisApp.close_requested(app)
    assert quit_calls == [1] and "1 task is still running" in asked[0]


def test_gemini_thought_signature_goes_back():
    from jarvis.local_agent import to_openai
    m = {"role": "assistant", "content": "", "tool_calls": [
        {"id": "a", "function": {"name": "computer_use", "arguments": "{}"},
         "extra_content": {"google": {"thought_signature": "sig"}}}]}
    assert to_openai(m)["tool_calls"][0]["extra_content"] == {"google": {"thought_signature": "sig"}}


def test_gemini_busy_message():
    from jarvis.local_agent import gemini_error
    assert "too busy" in gemini_error(503, '{"error": {"status": "UNAVAILABLE", "message": "high demand"}}')


class _FakeClock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def test_gemini_pacer_spaces_requests_to_the_minute_cap():
    from jarvis.local_agent import GeminiPacer
    clock = _FakeClock()
    p = GeminiPacer(clock=clock, sleep=clock.sleep)
    said = []
    for _ in range(10):
        p.wait_turn("gemini-3.5-flash-lite", status=said.append)
    assert clock.t == 1000.0 and not said  # 10 a minute go straight through
    p.wait_turn("gemini-3.5-flash-lite", status=said.append)
    assert 1059 < clock.t < 1062 and "Waiting" in said[0]
    for _ in range(5):
        p.wait_turn("gemini-3.6-flash")  # its own count, 5 a minute
    start = clock.t
    p.wait_turn("gemini-3.6-flash")
    assert clock.t - start > 55


def test_gemini_pacer_stop_ends_the_wait():
    import threading
    from jarvis.agent import Stopped
    from jarvis.local_agent import GeminiPacer
    clock = _FakeClock()
    p = GeminiPacer(clock=clock, sleep=clock.sleep)
    p.hold("m-flash", 30)
    stop = threading.Event()
    stop.set()
    with pytest.raises(Stopped):
        p.wait_turn("m-flash", stop=stop)


def test_rate_limit_info_reads_googles_reply():
    import json as _j
    from jarvis.local_agent import gemini_error, rate_limit_info
    minute = _j.dumps({"error": {"code": 429, "details": [
        {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [
            {"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier", "quotaValue": "15"}]},
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "37s"}]}})
    assert rate_limit_info(minute) == ("minute", 37.0, 15)
    day = _j.dumps([{"error": {"code": 429, "details": [
        {"violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}]}}])
    assert rate_limit_info(day)[0] == "day"
    assert "daily limit" in gemini_error(429, day)


def test_gemini_http_waits_out_a_minute_429_but_not_a_daily_one(monkeypatch):
    import json as _j
    from jarvis import local_agent as la
    clock = _FakeClock()
    monkeypatch.setattr(la, "PACER", la.GeminiPacer(clock=clock, sleep=clock.sleep))
    replies = [la.Http.Response(429, _j.dumps({"error": {"details": [{"retryDelay": "20s"}]}})),
               la.Http.Response(200, "{}")]
    monkeypatch.setattr(la.Http, "request", lambda self, *a, **k: replies.pop(0))
    h = la.GeminiHttp({})
    r = h.post("https://x/v1beta/openai/chat/completions", json={"model": "gemini-3.5-flash-lite"})
    assert r.status_code == 200 and clock.t >= 1020
    daily = _j.dumps({"error": {"details": [{"violations": [{"quotaId": "RequestsPerDay"}]}]}})
    replies[:] = [la.Http.Response(429, daily), la.Http.Response(200, "{}")]
    assert h.post("https://x/v1beta/openai/chat/completions", json={"model": "gemini-3.5-flash-lite"}).status_code == 429
