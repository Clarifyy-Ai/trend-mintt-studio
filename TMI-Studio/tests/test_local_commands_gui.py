"""The desktop diagnostics page runs a real command off the Tk event loop."""

import time
import tkinter as tk

import pytest

from tmi.gui import App
from tmi.studio import Studio


def _tk_unavailable_reason():
    """Return a reason string if Tk/ttk cannot initialize here, else None."""
    try:
        from tkinter import ttk

        root = tk.Tk()
        try:
            root.withdraw()
            ttk.Style(root).theme_names()
            ttk.Frame(root)
        finally:
            root.destroy()
    except Exception as exc:  # TclError (e.g. missing xpTheme.tcl), no display, etc.
        return f"Tk/ttk cannot initialize in this interpreter: {type(exc).__name__}: {exc}"
    return None


def test_diagnostics_page_runs_and_displays_verified_local_result(tmp_path, monkeypatch):
    reason = _tk_unavailable_reason()
    if reason:
        pytest.skip(reason)
    monkeypatch.setattr("tmi.gui.project_root", lambda: tmp_path)
    studio = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False)
    try:
        app = App(studio)
    except tk.TclError as exc:
        studio.close()
        pytest.skip(f"Tk/ttk failed while building the app window: {exc}")
    try:
        app.show("diagnostics")
        assert "python_version" in app.diagnostic_catalog
        app.diagnostic_picker.set("python_version")
        app._run_diagnostic()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and app._diagnostic_busy:
            app.root.update()
            time.sleep(0.02)
        assert not app._diagnostic_busy
        assert app.diagnostic_status.get() == "VERIFIED_SUCCESS"
        assert "python_version" in [app.diagnostic_tree.item(item, "values")[0]
                                    for item in app.diagnostic_tree.get_children()]
        assert '"verified": true' in app.diagnostic_detail.get("1.0", "end")
        assert studio.db.command_executions()[0]["verified"] is True
    finally:
        app.root.destroy()
        studio.close()
