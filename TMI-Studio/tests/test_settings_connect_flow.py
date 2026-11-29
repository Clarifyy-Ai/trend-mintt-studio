import json
import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from tmi.config import parse_env_text
from tmi.gui import App
from tmi.http_client import HttpResponse
from tmi.studio import Studio


def test_connect_saves_entered_key_then_offers_account_models(tmp_path, monkeypatch):
    monkeypatch.setattr("tmi.gui.project_root", lambda: tmp_path)

    def transport(method, url, headers, body, timeout):
        assert method == "GET" and body is None
        assert headers.get("Authorization") == "Bearer local-test-key"
        return HttpResponse(status=200, headers={}, body=json.dumps({"data": [{"id": "gpt-test-one"}, {"id": "gpt-test-two"}]}).encode())

    studio = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False, transport=transport)
    app = App(studio)
    try:
        app.show("settings")
        app.setting_vars["OPENAI_API_KEY"].set("local-test-key")
        app._connect_provider("openai", app.provider_status_vars["openai"])
        deadline = time.monotonic() + 3
        dialog = None
        while time.monotonic() < deadline:
            app.root.update()
            dialog = next((window for window in app.root.winfo_children() if isinstance(window, tk.Toplevel)), None)
            if dialog:
                break
            time.sleep(0.02)
        assert dialog is not None
        assert "OPENAI_API_KEY" not in parse_env_text((tmp_path / ".env").read_text(encoding="utf-8"))
        from tmi.vault import default_vault
        assert default_vault(tmp_path / ".env").get("OPENAI_API_KEY") == "local-test-key"
        picker = next(widget for widget in dialog.winfo_children() if isinstance(widget, ttk.Combobox))
        assert "gpt-test-two" in picker["values"]
        picker.set("gpt-test-two")
        button = next(widget for widget in dialog.winfo_children() if isinstance(widget, tk.Button))
        button.invoke()
        assert parse_env_text((tmp_path / ".env").read_text(encoding="utf-8"))["TMI_OPENAI_MODEL"] == "gpt-test-two"
        assert studio.active_agent()["model"] == "gpt-test-two"
    finally:
        app.root.destroy()
        studio.close()
