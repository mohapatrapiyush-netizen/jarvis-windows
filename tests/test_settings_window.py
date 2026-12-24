"""Opens the real Settings window (and panel) on Windows. Only runs when JARVIS_UI_TESTS=1 (ship.ps1 sets it),
because it puts windows on the screen for a moment."""
import os
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32" or os.environ.get("JARVIS_UI_TESTS") != "1",
                                reason="UI smoke test: Windows with JARVIS_UI_TESTS=1 only")


def test_settings_window_builds_every_tab(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    from jarvis.config import Settings
    monkeypatch.setattr(Settings, "save", lambda self: None)
    from jarvis import ui
    from jarvis.settings_ui import SettingsWindow

    s = Settings()
    s.voice = False
    app = ui.JarvisApp(s)
    try:
        sw = SettingsWindow(app, tab="AI")
        sw.win.update()
        names = [sw.nb.tab(i, "text") for i in range(sw.nb.index("end"))]
        assert names == ["General", "Appearance", "Voice", "AI", "Privacy"]
        x0, y0, aw, ah = sw._work_area()
        for i, (canvas, inner) in enumerate(sw._canvases):
            sw.nb.select(i)
            sw.win.update()
            assert len(inner.winfo_children()) > 3, names[i]
            assert canvas.winfo_height() > 100, names[i]
        bar = sw._bar
        assert bar.winfo_rooty() + bar.winfo_height() <= y0 + ah  # Save is on screen
        sw.win.destroy()
    finally:
        app.root.destroy()
