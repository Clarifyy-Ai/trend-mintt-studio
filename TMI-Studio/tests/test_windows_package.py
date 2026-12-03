"""Release assembly contract: missing runtime files and private data fail closed."""

from pathlib import Path

import pytest

from tools import assemble_windows_release as package


def _fake_complete(root: Path) -> None:
    for name in package.REQUIRED_FILES:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"test")


def test_package_requires_runtime_files(tmp_path, monkeypatch):
    _fake_complete(tmp_path)
    monkeypatch.setattr(package, "_check_tool", lambda _path: None)
    assert len(package.validate_package(tmp_path)) == len(package.REQUIRED_FILES)
    (tmp_path / "tools" / "ffprobe.exe").unlink()
    with pytest.raises(RuntimeError, match="ffprobe.exe"):
        package.validate_package(tmp_path)


def test_package_rejects_owner_secrets_but_allows_certifi_ca(tmp_path, monkeypatch):
    _fake_complete(tmp_path)
    monkeypatch.setattr(package, "_check_tool", lambda _path: None)
    ca = tmp_path / "_internal" / "certifi" / "cacert.pem"
    ca.parent.mkdir(parents=True)
    ca.write_text("public certificate bundle", encoding="utf-8")
    package.validate_package(tmp_path)
    (tmp_path / ".env").write_text("SECRET=test", encoding="utf-8")
    with pytest.raises(RuntimeError, match="Private file"):
        package.validate_package(tmp_path)


def test_package_allows_browser_vendor_files_but_not_env(tmp_path, monkeypatch):
    _fake_complete(tmp_path)
    monkeypatch.setattr(package, "_check_tool", lambda _path: None)
    pem = tmp_path / "playwright-browsers" / "chromium-1" / "chrome.pem"
    pem.parent.mkdir(parents=True)
    pem.write_text("vendor certificate", encoding="utf-8")
    package.validate_package(tmp_path)
    (tmp_path / "playwright-browsers" / ".env").write_text("SECRET=1", encoding="utf-8")
    with pytest.raises(RuntimeError, match="Private file"):
        package.validate_package(tmp_path)


def test_set_aside_renames_never_deletes(tmp_path):
    release = tmp_path / "TMI Studio"
    release.mkdir()
    (release / "keep.txt").write_text("x", encoding="utf-8")
    moved = package.set_aside(release)
    assert not release.exists() and (moved / "keep.txt").is_file() and ".prev-" in moved.name


def test_installer_script_preserves_user_data():
    iss = (package.ROOT / "installer" / "TMIStudio.iss").read_text(encoding="utf-8")
    assert "PrivilegesRequired=lowest" in iss
    assert "TrendMinttStudio" not in iss.split("[UninstallDelete]")[-1] or "[UninstallDelete]" not in iss
