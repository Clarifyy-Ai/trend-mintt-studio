"""The desktop request field routes to the real local task engine."""

from tmi.gui import App
from tmi.input_manager import import_input
from tmi.pipeline import create_episode
from tmi.studio import Studio


def test_inputs_page_previews_and_queues_supported_request(tmp_path, monkeypatch):
    monkeypatch.setattr("tmi.gui.project_root", lambda: tmp_path)
    source = tmp_path / "note.txt"
    source.write_text("Owner provided file", encoding="utf-8")
    studio = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False,
                         transport=lambda *_: (_ for _ in ()).throw(AssertionError("No network expected")))
    create_episode(studio, "episode-a", "Local project")
    item = import_input(studio, source, "episode-a")
    app = App(studio)
    try:
        app.show("inputs")
        app.io_project.set("episode-a")
        app._refresh_input_workspace()
        app.input_tree.selection_set(item["id"])
        app.inspection_request.set("Inspect this file")
        app._preview_input_inspection()
        assert "READY_TO_QUEUE" in app.io_status.get()
        app._queue_input_inspection()
        assert len(studio.db.universal_tasks("episode-a")) == 1
        assert studio.db.jobs(10)[0]["kind"] == "universal_inspection"
        assert "queued" in app.io_status.get().lower()
    finally:
        app.root.destroy()
        studio.close()
