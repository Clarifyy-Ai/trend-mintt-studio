from pathlib import Path

import pytest

from tmi import updater


def test_version_comparison():
    assert updater.is_newer("0.6.1", "0.6.0")
    assert updater.is_newer("0.10.0", "0.9.9")
    assert not updater.is_newer("0.6.0", "0.6.0")
    assert not updater.is_newer("0.5.9", "0.6.0")
    assert not updater.is_newer("bad", "0.6.0")
    assert updater.parse_version("1.2") is None


def _mk(folder: Path, *names):
    for n in names:
        (folder / n).write_bytes(b"x")


def test_check_picks_newest(tmp_path):
    _mk(tmp_path, "TMI-Studio-Setup-0.6.0.exe", "TMI-Studio-Setup-0.10.1.exe", "TMI-Studio-Setup-0.7.0.exe", "other.exe")
    r = updater.check("0.6.0", tmp_path)
    assert r["available"] and r["latest"] == "0.10.1" and r["file"] == "TMI-Studio-Setup-0.10.1.exe"
    assert not updater.check("0.10.1", tmp_path)["available"]


def test_check_unconfigured(monkeypatch):
    monkeypatch.delenv("TMI_UPDATE_DIR", raising=False)
    assert updater.check("0.6.0")["configured"] is False


@pytest.mark.parametrize("name", ["..\TMI-Studio-Setup-9.0.0.exe", "../TMI-Studio-Setup-9.0.0.exe",
                                  "TMI-Studio-Setup-9.0.0.exe.bat", "evil.exe", "", "TMI-Studio-Setup-0.5.0.exe",
                                  "TMI-Studio-Setup-9.9.9.exe"])
def test_validate_rejects(tmp_path, name):
    _mk(tmp_path, "TMI-Studio-Setup-0.5.0.exe")
    with pytest.raises(ValueError):
        updater.validate_installer(name, tmp_path, current="0.6.0")


def test_validate_accepts(tmp_path):
    _mk(tmp_path, "TMI-Studio-Setup-0.7.0.exe")
    assert updater.validate_installer("TMI-Studio-Setup-0.7.0.exe", tmp_path, "0.6.0").name == "TMI-Studio-Setup-0.7.0.exe"


def test_launch_requires_config(monkeypatch):
    monkeypatch.delenv("TMI_UPDATE_DIR", raising=False)
    with pytest.raises(ValueError):
        updater.launch("TMI-Studio-Setup-9.0.0.exe")
