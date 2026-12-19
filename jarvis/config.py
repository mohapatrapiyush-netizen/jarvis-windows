"""Settings in %APPDATA%\\Jarvis\\config.json; the API key in Windows Credential Manager."""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from . import APP_NAME

KEYRING_SERVICE = "Jarvis-Anthropic"
KEYRING_USER = "api-key"

MODES = ("act", "confirm", "point")
EFFORTS = ("low", "medium", "high", "xhigh", "max")


def app_dir() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home() / ".config")
    d = Path(base) / APP_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d


@dataclass
class Settings:
    model: str = "claude-opus-5-5"
    effort: str = "medium"
    fast_mode: bool = False
    # act: do it. confirm: ask before each batch of actions. point: only show where, never click or type.
    mode: str = "act"
    voice: bool = True
    whisper_model: str = "base.en"
    speak_replies: bool = True
    hotkey: str = "ctrl+space"
    # Long edge, in pixels, of the screenshot sent to the model.
    screenshot_long_edge: int = 1366
    max_turns: int = 40
    # Keep the conversation for follow-ups ("now the second one") for this many seconds.
    follow_up_seconds: int = 180
    demo: bool = False
    extra: dict = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path | None = None) -> "Settings":
        path = path or app_dir() / "config.json"
        s = cls()
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {}
            known = {f.name for f in fields(cls)}
            for k, v in data.items():
                if k in known:
                    setattr(s, k, v)
        s.validate()
        return s

    def validate(self) -> None:
        if self.mode not in MODES:
            self.mode = "act"
        if self.effort not in EFFORTS:
            self.effort = "medium"
        self.screenshot_long_edge = max(640, min(int(self.screenshot_long_edge), 1920))
        self.max_turns = max(1, min(int(self.max_turns), 200))

    def save(self, path: Path | None = None) -> None:
        path = path or app_dir() / "config.json"
        path.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")


def get_api_key() -> str | None:
    env = os.environ.get("ANTHROPIC_API_KEY")
    if env:
        return env
    try:
        import keyring

        return keyring.get_password(KEYRING_SERVICE, KEYRING_USER)
    except Exception:
        return None


def set_api_key(key: str) -> None:
    import keyring

    if key:
        keyring.set_password(KEYRING_SERVICE, KEYRING_USER, key.strip())
    else:
        try:
            keyring.delete_password(KEYRING_SERVICE, KEYRING_USER)
        except Exception:
            pass
