from __future__ import annotations

import argparse
import sys

from .screen import make_dpi_aware


def _setup_streams() -> None:
    """pythonw has no console: send errors to a log file. A console gets UTF-8 so any text prints."""
    from .config import app_dir

    if sys.stderr is None or sys.stdout is None:
        log = open(app_dir() / "jarvis.log", "a", encoding="utf-8", buffering=1)
        sys.stderr = sys.stderr or log
        sys.stdout = sys.stdout or log
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def main(argv: list[str] | None = None) -> int:
    _setup_streams()
    make_dpi_aware()  # must happen before any window or screenshot
    p = argparse.ArgumentParser(prog="jarvis", description="Voice and screen agent for Windows.")
    p.add_argument("--text", help="Run one request without the bar, then exit.")
    p.add_argument("--mode", choices=["act", "confirm", "point"], help="Override the mode for this run.")
    p.add_argument("--demo", action="store_true", help="Use the scripted demo model (no key, no network).")
    p.add_argument("--local", action="store_true", help="Use the local model in Ollama for this run.")
    p.add_argument("--yes", action="store_true", help="With --text --mode confirm: allow every step.")
    args = p.parse_args(argv)

    from .config import Settings

    settings = Settings.load()
    if args.mode:
        settings.mode = args.mode
    if args.demo:
        settings.demo = True

    if args.text:
        from .agent import Agent, NullUI
        from .screen import Screen

        ui = NullUI()
        if args.yes:
            ui.confirm = lambda summary: True  # type: ignore[method-assign]
        screen = Screen(settings.screenshot_long_edge)
        if args.local or (settings.provider == "local" and not settings.demo):
            from .local_agent import LocalAgent

            agent = LocalAgent(settings, screen, ui=ui)
        else:
            agent = Agent(settings, screen, ui=ui)
        result = agent.run(args.text)
        print(result.text)
        print(f"[done] ok={result.ok} turns={result.turns} actions={result.actions}", file=sys.stderr)
        return 0 if result.ok else 1

    from .ui import JarvisApp

    JarvisApp(settings).run()
    return 0
