"""Settings in %APPDATA%\\Jarvis\\config.json; the API key in Windows Credential Manager."""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from . import APP_NAME

KEYRING_SERVICE = "Jarvis-Anthropic"
KEYRING_USER = "api-key"

MODES = ("chat", "act", "confirm", "point")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
MODELS = {
    "claude-opus-5-5": "Opus 5.5 (best balance)",
    "claude-sonnet-5-5": "Sonnet 5.5 (faster, cheaper)",
    "claude-haiku-5-5": "Haiku 5.5 (fastest, cheapest)",
    "claude-fable-5-2": "Fable 5.2 (most capable, priciest)",
    "claude-opus-5": "Opus 5",
}
FAST_MODE_MODELS = {"claude-opus-5-5", "claude-fable-5-2"}
PERSONALITIES = ("butler", "friendly", "concise")
LOCAL_BACKENDS = {"ollama": "Ollama", "lmstudio": "LM Studio", "fastflowlm": "FastFlowLM (NPU)"}
OPENAI_BACKENDS = ("lmstudio", "fastflowlm", "gemini")  # these speak /v1/chat/completions
PROVIDERS = {
    "auto": "Claude, or the local model if Claude can't be used",
    "claude": "Claude only",
    "local": "Local model only (free, offline)",
    "gemini": "Google Gemini free tier (screenshots go to Google)",
}
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
GEMINI_MODELS = {"gemini-3.8-flash": "Gemini 3.8 Flash (free tier)", "gemini-3.6-flash": "Gemini 3.6 Flash (free tier)",
                 "gemini-3.5-flash-lite": "Gemini 3.5 Flash-Lite (free tier, fastest)"}
GEMINI_KEYRING_SERVICE = "Jarvis-Gemini"


def app_dir() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home() / ".config")
    d = Path(base) / APP_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d


UI_SIZES = {75: "Smallest (75%)", 85: "Smaller (85%)", 100: "Normal (100%)", 115: "Bigger (115%)",
            130: "Biggest (130%)"}


@dataclass
class Settings:
    # AI
    model: str = "claude-opus-5-5"
    effort: str = "medium"
    fast_mode: bool = False
    # act: do it. confirm: ask before each batch of actions. point: only show where, never click or type.
    mode: str = "act"
    max_turns: int = 40
    max_parallel: int = 8
    # Long edge, in pixels, of the screenshot sent to the model.
    screenshot_long_edge: int = 1366
    # Keep the conversation for follow-ups ("now the second one") for this many seconds.
    follow_up_seconds: int = 180
    demo: bool = False
    # Which brain: auto (Claude, or the local model when Claude can't be used, e.g. out of credits),
    # claude (Claude only) or local (the local model only; free, offline, weaker at clicking).
    provider: str = "auto"
    local_backend: str = "ollama"  # ollama, lmstudio or fastflowlm
    local_url: str = "http://127.0.0.1:11434"  # Ollama
    local_model: str = "qwen3-vl:4b-instruct"
    lmstudio_url: str = "http://127.0.0.1:1234"
    lmstudio_model: str = "qwen/qwen3-vl-4b"
    fastflowlm_url: str = "http://127.0.0.1:52625"  # FastFlowLM runs models on the Ryzen AI NPU
    fastflowlm_model: str = "qwen3vl-it:4b"
    gemini_model: str = "gemini-3.8-flash"  # only used when provider is "gemini"; never a fallback
    # Personal
    user_name: str = ""
    personality: str = "butler"
    # Voice in
    voice: bool = True
    whisper_model: str = "base.en"
    # Voice out
    speak_replies: bool = True
    tts_engine: str = "natural"  # natural (Microsoft neural voices, online) or windows (offline)
    tts_voice: str = "en-GB-RyanNeural"
    tts_rate: int = 0  # percent, -50..50
    tts_pitch: int = 0  # Hz, -20..20
    # Look and feel
    theme: str = "Arc Reactor"
    appearance: str = "dark"  # dark, light or system
    avatar_size: int = 84
    opacity: float = 0.97
    show_in_screen_share: bool = False
    avatar_x: int = -1
    avatar_y: int = -1
    ui_size_pct: int = 100  # Interface size, on top of the screen's own scaling
    panel_expanded: bool = False
    character: str = "orb"  # who the avatar is: see characters.CHARACTERS
    panel_size: list = field(default_factory=list)  # [width, height] of the expanded panel, in pixels
    show_reasoning: bool = True  # write what Jarvis is thinking and doing into the panel as it works
    local_screenshot: int = 768  # long edge of screenshots for the local model: smaller is faster
    memory_on: bool = True  # remember facts and preferences between tasks and chats (memory.json)
    learn_automatically: bool = True  # let Jarvis add notes it picks up while working
    auto_compact: bool = True  # summarise earlier parts of long tasks and chats instead of dropping them
    share_mouse: bool = True  # borrow the pointer for an instant per click instead of taking it over
    # System
    hotkey: str = "ctrl+space"
    start_with_windows: bool = False
    extra: dict = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path | None = None) -> "Settings":
        path = path or app_dir() / "config.json"
        s = cls()
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8-sig"))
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
        if self.personality not in PERSONALITIES:
            self.personality = "butler"
        if self.appearance not in ("dark", "light", "system"):
            self.appearance = "dark"
        from .characters import CHARACTERS

        if self.character not in CHARACTERS:
            self.character = "orb"
        if self.provider not in PROVIDERS:
            self.provider = "auto"
        self.local_url = (self.local_url or "http://127.0.0.1:11434").strip()
        self.local_model = (self.local_model or "qwen3-vl:4b-instruct").strip()
        if self.local_backend not in LOCAL_BACKENDS:
            self.local_backend = "ollama"
        self.lmstudio_url = (self.lmstudio_url or "http://127.0.0.1:1234").strip()
        self.lmstudio_model = (self.lmstudio_model or "qwen/qwen3-vl-4b").strip()
        self.fastflowlm_url = (self.fastflowlm_url or "http://127.0.0.1:52625").strip()
        self.fastflowlm_model = (self.fastflowlm_model or "qwen3vl-it:4b").strip()
        self.gemini_model = (self.gemini_model or "gemini-3.8-flash").strip()
        if self.tts_engine not in ("natural", "windows"):
            self.tts_engine = "natural"
        self.screenshot_long_edge = max(640, min(int(self.screenshot_long_edge), 1920))
        self.max_turns = max(1, min(int(self.max_turns), 200))
        self.max_parallel = max(1, min(int(self.max_parallel), 8))
        self.avatar_size = max(56, min(int(self.avatar_size), 160))
        self.opacity = max(0.6, min(float(self.opacity), 1.0))
        if self.ui_size_pct not in UI_SIZES:
            self.ui_size_pct = 100
        self.tts_rate = max(-50, min(int(self.tts_rate), 50))
        self.tts_pitch = max(-20, min(int(self.tts_pitch), 20))
        if not (isinstance(self.panel_size, list) and len(self.panel_size) == 2
                and all(isinstance(v, (int, float)) for v in self.panel_size)):
            self.panel_size = []
        self.panel_size = [int(v) for v in self.panel_size]
        try:
            self.local_screenshot = min(1600, max(480, int(self.local_screenshot)))
        except (TypeError, ValueError):
            self.local_screenshot = 768
        if self.fast_mode and self.model not in FAST_MODE_MODELS:
            self.fast_mode = False

    def local_target(self) -> tuple[str, str, str]:
        """(backend, address, model) of the non-Claude model in use. Gemini only when picked outright: the "auto"
        fallback always stays on this PC."""
        if self.provider == "gemini":
            return "gemini", GEMINI_URL, self.gemini_model
        if self.local_backend == "lmstudio":
            return "lmstudio", self.lmstudio_url, self.lmstudio_model
        if self.local_backend == "fastflowlm":
            return "fastflowlm", self.fastflowlm_url, self.fastflowlm_model
        return "ollama", self.local_url, self.local_model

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


def get_gemini_key() -> str | None:
    env = os.environ.get("GEMINI_API_KEY")
    if env:
        return env
    try:
        import keyring

        return keyring.get_password(GEMINI_KEYRING_SERVICE, KEYRING_USER)
    except Exception:
        return None


def set_gemini_key(key: str) -> None:
    import keyring

    if key:
        keyring.set_password(GEMINI_KEYRING_SERVICE, KEYRING_USER, key.strip())
    else:
        try:
            keyring.delete_password(GEMINI_KEYRING_SERVICE, KEYRING_USER)
        except Exception:
            pass


def set_api_key(key: str) -> None:
    import keyring

    if key:
        keyring.set_password(KEYRING_SERVICE, KEYRING_USER, key.strip())
    else:
        try:
            keyring.delete_password(KEYRING_SERVICE, KEYRING_USER)
        except Exception:
            pass
