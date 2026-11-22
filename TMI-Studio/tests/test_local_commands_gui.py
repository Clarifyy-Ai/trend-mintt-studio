"""The desktop diagnostics page runs a real command off the Tk event loop."""

import time

from tmi.gui import App
from tmi.studio import Studio


def test_diagnostics_page_runs_and_displays_verified_local_result(tmp_path, monkeypatch):
    monkeypatch.setattr("tmi.gui.project_root", lambda: tmp_path)
    studio = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False)
    app = App(studio)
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
