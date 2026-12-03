"""Production-readiness helpers: corrupt databases, the lock, onboarding, and GitHub release names."""

import sqlite3
from pathlib import Path

from tmi import updater
from tmi.db import Database
from tmi.db_core.startup import quarantine_if_corrupt, schema_is_behind
from tmi.instance_lock import SingleInstance
from tmi.product import complete_onboarding, guide_markdown, read_status, self_test


def test_corrupt_database_is_kept(tmp_path):
    path = tmp_path / "studio.db"
    path.write_bytes(b"this is not sqlite")
    moved = quarantine_if_corrupt(path)
    assert moved is not None and moved.is_file()
    assert moved.read_bytes() == b"this is not sqlite"
    assert not path.exists()
    assert moved.with_suffix(moved.suffix + ".txt").is_file() or Path(str(moved) + ".txt").is_file()


def test_fresh_database_is_not_treated_as_an_upgrade(tmp_path):
    db = Database(tmp_path / "studio.db")
    assert schema_is_behind(db._conn) is False
    assert db.quarantined is None
    assert db.pre_upgrade_backup is None


def test_recorded_schema_behind_head():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE schema_version (component TEXT, version INT, name TEXT, applied_at TEXT)")
    conn.execute("INSERT INTO schema_version VALUES ('studio', 1, 'baseline', 't')")
    assert schema_is_behind(conn) is True


def test_onboarding_and_self_test(tmp_path):
    db = Database(tmp_path / "studio.db")
    status = read_status(db)
    assert status["onboarding_complete"] is False
    assert status["version"] == "0.7.0"
    done = self_test(db)
    assert done["ok"] is True and done["read_back"] is True
    assert complete_onboarding(db)["onboarding_complete"] is True
    assert "Trend Mintt Studio" in guide_markdown()


def test_second_instance_is_refused(tmp_path):
    first = SingleInstance(tmp_path / "instance.lock")
    second = SingleInstance(tmp_path / "instance.lock")
    assert first.acquire() is True
    assert second.acquire() is False
    first.release()
    assert second.acquire() is True
    second.release()


def test_github_release_picks_the_versioned_installer():
    payload = {"tag_name": "v0.8.0", "assets": [
        {"name": "TrendMinttStudio-Setup.exe",
         "browser_download_url": "https://github.com/Clarifyy-Ai/trend-mintt-studio/releases/download/v0.8.0/TrendMinttStudio-Setup.exe"},
        {"name": "TrendMinttStudio-Setup-0.8.0.exe",
         "browser_download_url": "https://github.com/Clarifyy-Ai/trend-mintt-studio/releases/download/v0.8.0/TrendMinttStudio-Setup-0.8.0.exe"},
        {"name": "TrendMinttStudio-Setup-0.8.0.exe.sha256",
         "browser_download_url": "https://github.com/Clarifyy-Ai/trend-mintt-studio/releases/download/v0.8.0/TrendMinttStudio-Setup-0.8.0.exe.sha256"},
        {"name": "TrendMinttStudio-Setup-9.0.0.exe",
         "browser_download_url": "https://evil.example/TrendMinttStudio-Setup-9.0.0.exe"},
    ]}
    info = updater.from_github_payload(payload, "0.7.0")
    assert info["available"] is True
    assert info["latest"] == "0.8.0"
    assert info["file"] == "TrendMinttStudio-Setup-0.8.0.exe"
    assert info["sha_url"].endswith(".sha256")
    assert updater.from_github_payload(payload, "0.8.0")["available"] is False


def test_github_check_is_off_under_pytest(monkeypatch):
    monkeypatch.delenv("TMI_UPDATE_DIR", raising=False)
    monkeypatch.delenv("TMI_UPDATE_GITHUB", raising=False)
    assert updater.github_updates_enabled() is False
    assert updater.check("0.7.0")["configured"] is False
