"""Safety net: these tests also run on Windows, on a PC someone is using. Never touch the real mouse,
keyboard focus or windows unless a test replaces these on purpose."""
import pytest

from jarvis import desktop, inputs


@pytest.fixture(autouse=True)
def _no_real_desktop(monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))  # never read or write the real memory, skills, chats
    pos = [0, 0]
    monkeypatch.setattr(inputs, "move_to", lambda x, y: pos.__setitem__(slice(None), [int(x), int(y)]))
    monkeypatch.setattr(inputs, "cursor_pos", lambda: tuple(pos))
    monkeypatch.setattr(inputs, "clip_cursor", lambda xy: None)
    monkeypatch.setattr(inputs, "key_state", lambda vk: False)
    monkeypatch.setattr(inputs, "idle_ms", lambda: 10 ** 6)
    monkeypatch.setattr(inputs, "_send", lambda *a: None)
    monkeypatch.setattr(desktop, "foreground_window", lambda: 0)
    monkeypatch.setattr(desktop, "window_at", lambda x, y: 0)
    monkeypatch.setattr(desktop, "bring_to_front", lambda h: None)
    yield
