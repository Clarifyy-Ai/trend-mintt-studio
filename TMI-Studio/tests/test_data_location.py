from pathlib import Path

import pytest

from tmi import paths
from tmi.data_migration import MigrationError, migrate, plan_migration


def test_user_data_dir_per_platform(tmp_path):
    env = {"LOCALAPPDATA": str(tmp_path / "local"), "USERPROFILE": str(tmp_path)}
    assert paths.user_data_dir(env, "win32") == tmp_path / "local" / "TrendMinttStudio" / "data"
    assert paths.user_data_dir({"HOME": str(tmp_path)}, "darwin") == \
        tmp_path / "Library" / "Application Support" / "TrendMinttStudio" / "data"
    assert paths.user_data_dir({"HOME": str(tmp_path), "XDG_DATA_HOME": str(tmp_path / "x")}, "linux") == \
        tmp_path / "x" / "TrendMinttStudio" / "data"
    assert paths.user_data_dir({"HOME": str(tmp_path)}, "linux") == \
        tmp_path / ".local" / "share" / "TrendMinttStudio" / "data"


def test_default_data_dir_is_not_in_repo(monkeypatch, tmp_path):
    monkeypatch.delenv("TMI_DATA_DIR", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    d = paths.data_dir()
    assert paths.project_root() not in d.parents
    assert d.name == "data" and d.parent.name == "TrendMinttStudio"
    assert paths.data_dir(paths.project_root()) == d


def test_env_and_explicit_root_win(monkeypatch, tmp_path):
    monkeypatch.setenv("TMI_DATA_DIR", str(tmp_path / "env"))
    assert paths.data_dir() == (tmp_path / "env").resolve()
    monkeypatch.delenv("TMI_DATA_DIR")
    assert paths.data_dir(tmp_path) == tmp_path / "data"


@pytest.mark.parametrize("p", [
    "C:/Users/a/OneDrive/Documents/x", "C:/Users/a/OneDrive - Contoso/x", "/home/a/Dropbox/x",
    "/Users/a/Library/Mobile Documents/com~apple~CloudDocs/x", "G:/My Drive/x", "/Users/a/Google Drive/x",
])
def test_is_synced_path_segments(p):
    assert paths.is_synced_path(p, environ={})


def test_is_synced_path_env_and_negative(tmp_path):
    synced = tmp_path / "CloudRoot"
    assert paths.is_synced_path(synced / "a", environ={"OneDriveCommercial": str(synced)})
    assert not paths.is_synced_path(tmp_path / "plain", environ={})


def test_browser_refuses_synced_profile(monkeypatch, tmp_path):
    from tmi.tools import browser_control as bc
    s = bc.BrowserSession(profile_dir=tmp_path / "OneDrive" / "browser_profile",
                          screenshot_dir=tmp_path / "shots")
    try:
        with pytest.raises(bc.BrowserError, match="cloud-synced"):
            s._ensure()
        assert not (tmp_path / "OneDrive").exists()
        bc.check_profile_location(tmp_path / "local" / "browser_profile")  # no raise
    finally:
        s.shutdown()


def _seed(old: Path):
    (old / "episodes" / "e1").mkdir(parents=True)
    (old / "studio.db").write_bytes(b"db")
    (old / "episodes" / "e1" / "episode.json").write_text("{}")


def test_plan_and_migrate_copy_only(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    _seed(old)
    plan = plan_migration(old, new)
    assert plan["file_count"] == 2 and plan["total_bytes"] == 4 and plan["can_migrate"]
    assert migrate(old, new, approved=False)["status"] == "not_approved"
    assert not new.exists()
    res = migrate(old, new, approved=True)
    assert res["copied"] == 2
    assert (new / "studio.db").read_bytes() == b"db"
    assert (old / "studio.db").exists() and (old / "episodes" / "e1" / "episode.json").exists()


def test_migrate_refuses_existing_db(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    _seed(old)
    new.mkdir()
    (new / "studio.db").write_bytes(b"keep")
    assert not plan_migration(old, new)["can_migrate"]
    with pytest.raises(MigrationError):
        migrate(old, new, approved=True)
    assert (new / "studio.db").read_bytes() == b"keep"


def test_cli_data_migrate_dry_run(monkeypatch, tmp_path, capsys):
    from tmi import cli
    old, new = tmp_path / "old", tmp_path / "new"
    _seed(old)
    monkeypatch.setattr(paths, "legacy_data_dir", lambda: old)
    monkeypatch.setenv("TMI_DATA_DIR", str(new))
    assert cli.main(["data", "migrate"]) == 0
    assert "not_approved" in capsys.readouterr().out and not new.exists()
    assert cli.main(["data", "migrate", "--yes"]) == 0
    assert (new / "studio.db").exists() and (old / "studio.db").exists()
