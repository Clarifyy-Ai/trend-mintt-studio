"""Project copies and exports must preserve the source and omit credentials."""

import json
import zipfile
from argparse import Namespace

import pytest

from tmi.cli import project_cmd
from tmi.pipeline import create_episode, load_episode
from tmi.project_management import duplicate_episode, export_episode, set_episode_archived
from tmi.studio import Studio
from tmi.util import read_json, write_json


def _studio(tmp_path):
    return Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False)


def test_archive_restore_and_duplicate_creates_unapproved_draft(tmp_path):
    studio = _studio(tmp_path)
    try:
        original = create_episode(studio, "EP100", "Ancient history")
        root = studio.settings.data_dir / "episodes" / "EP100"
        record = read_json(root / "episode.json")
        record["publish_ready"] = True
        record["stages"] = {"render": {"status": "done"}}
        write_json(root / "episode.json", record)
        write_json(root / "owner_input.json", {"asset": str(root / "images" / "still.png")})
        (root / "images").mkdir()
        (root / "images" / "still.png").write_bytes(b"source media")
        (root / ".env").write_text("SECRET=should-not-copy")
        (root / "renders").mkdir()
        (root / "renders" / "long.mp4").write_bytes(b"old export")
        assert set_episode_archived(studio, "EP100", True)["archived"]
        assert load_episode(studio, "EP100")["archived"]
        assert not set_episode_archived(studio, "EP100", False)["archived"]
        clone = duplicate_episode(studio, "EP100", "EP101")
        copied = studio.settings.data_dir / "episodes" / "EP101"
        assert clone["requires_review"]
        assert load_episode(studio, "EP101")["publish_ready"] is False
        assert load_episode(studio, "EP101")["stages"] == {}
        assert (copied / "images" / "still.png").read_bytes() == b"source media"
        assert read_json(copied / "owner_input.json")["asset"] == str(copied / "images" / "still.png")
        assert not (copied / ".env").exists()
        assert not (copied / "renders").exists()
        assert (root / "renders" / "long.mp4").exists()
    finally:
        studio.close()


def test_export_has_manifest_and_excludes_credentials(tmp_path):
    studio = _studio(tmp_path)
    try:
        create_episode(studio, "EP102", "Science")
        root = studio.settings.data_dir / "episodes" / "EP102"
        (root / "notes.md").write_text("Checked notes", encoding="utf-8")
        (root / "credentials.json").write_text("private")
        (root / "private.pem").write_text("private")
        path = tmp_path / "EP102.zip"
        result = export_episode(studio, "EP102", path)
        assert result["files"] == 2
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            assert set(names) == {"episode.json", "notes.md", "export_manifest.json"}
            manifest = json.loads(archive.read("export_manifest.json"))
            assert len(manifest["files"]) == 2
            assert all(len(item["sha256"]) == 64 for item in manifest["files"])
        with pytest.raises(Exception, match="already exists"):
            export_episode(studio, "EP102", path)
    finally:
        studio.close()


def test_cli_project_actions_use_same_backend(tmp_path, capsys):
    studio = _studio(tmp_path)
    try:
        create_episode(studio, "EP103", "Mystery")
        assert project_cmd(studio, Namespace(project_cmd="archive", episode_id="EP103")) == 0
        assert '"archived": true' in capsys.readouterr().out
        assert project_cmd(studio, Namespace(project_cmd="restore", episode_id="EP103")) == 0
        assert '"archived": false' in capsys.readouterr().out
        assert project_cmd(studio, Namespace(project_cmd="duplicate", episode_id="EP103", new_id="EP104")) == 0
        assert load_episode(studio, "EP104")["requires_review_after_duplicate"]
    finally:
        studio.close()
