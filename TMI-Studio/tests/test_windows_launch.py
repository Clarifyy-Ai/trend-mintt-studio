"""Frozen-app path, port and browser-cache decisions. No Windows build required."""

from pathlib import Path

import pytest

from tmi import browser_setup, paths, updater
from tmi.webapp import PREFERRED_PORT, PortBusy, choose_port


def test_resource_path_prefers_files_beside_the_exe(monkeypatch, tmp_path):
    install = tmp_path / "install"
    bundle = tmp_path / "bundle"
    (install / "assets" / "fonts").mkdir(parents=True)
    (install / "assets" / "fonts" / "a.ttf").write_bytes(b"installed")
    (bundle / "assets" / "fonts").mkdir(parents=True)
    (bundle / "assets" / "fonts" / "a.ttf").write_bytes(b"bundled")
    monkeypatch.setattr(paths, "project_root", lambda: install)
    monkeypatch.setattr(paths, "bundle_dir", lambda: bundle)
    assert paths.resource_path("assets", "fonts", "a.ttf").read_bytes() == b"installed"


def test_resource_path_falls_back_to_the_bundle(monkeypatch, tmp_path):
    install = tmp_path / "install"
    bundle = tmp_path / "bundle"
    target = bundle / "tmi" / "web" / "dist"
    target.mkdir(parents=True)
    (target / "index.html").write_text("ui", encoding="utf-8")
    monkeypatch.setattr(paths, "project_root", lambda: install)
    monkeypatch.setattr(paths, "bundle_dir", lambda: bundle)
    assert paths.resource_path("tmi", "web", "dist", "index.html") == target / "index.html"


def test_choose_port_prefers_8765():
    assert choose_port(0, bind=lambda port, host: port == PREFERRED_PORT, reserve=lambda: 1) == PREFERRED_PORT


def test_choose_port_fallback_is_logged(monkeypatch):
    notes = []
    monkeypatch.setattr("tmi.webapp._startup_note", notes.append)
    port = choose_port(0, bind=lambda port, host: False, reserve=lambda: 43210)
    assert port == 43210
    assert notes and str(PREFERRED_PORT) in notes[0]


def test_explicit_busy_port_is_an_error():
    with pytest.raises(PortBusy, match="already in use"):
        choose_port(PREFERRED_PORT, bind=lambda port, host: False)


def test_explicit_free_port_is_kept():
    assert choose_port(8771, bind=lambda port, host: port == 8771) == 8771


def test_bundled_browsers_win_over_the_user_cache(tmp_path):
    install = tmp_path / "app"
    (install / "playwright-browsers" / "chromium-1").mkdir(parents=True)
    user = tmp_path / "TrendMinttStudio"
    chosen, source = browser_setup.select_browser_dir(install, user, {}, frozen=True)
    assert source == "bundled"
    assert chosen == install / "playwright-browsers"


def test_frozen_app_without_a_bundle_uses_the_data_sibling(tmp_path):
    install = tmp_path / "app"
    user = tmp_path / "TrendMinttStudio"
    chosen, source = browser_setup.select_browser_dir(
        install, user, {"TMI_DATA_DIR": str(user / "data")}, frozen=True)
    assert source == "user"
    assert chosen == user / "ms-playwright"


def test_dev_checkout_keeps_the_default_playwright_cache(tmp_path):
    install = tmp_path / "src"
    user = tmp_path / "TrendMinttStudio"
    chosen, source = browser_setup.select_browser_dir(
        install, user, {"LOCALAPPDATA": str(tmp_path / "Local")}, frozen=False)
    assert source == "default"
    assert chosen == tmp_path / "Local" / "ms-playwright"


def test_explicit_browser_path_is_honored(tmp_path):
    custom = tmp_path / "custom"
    chosen, source = browser_setup.select_browser_dir(
        tmp_path / "app", tmp_path / "user", {"PLAYWRIGHT_BROWSERS_PATH": str(custom)}, frozen=True)
    assert source == "env" and chosen == custom


def test_downloads_are_blocked_under_pytest():
    assert browser_setup.downloads_allowed() is False


def test_installer_script_names_and_shortcuts():
    iss = (Path(__file__).resolve().parents[1] / "installer" / "TMIStudio.iss").read_text(encoding="utf-8")
    assert "OutputBaseFilename=TrendMinttStudio-Setup-{#AppVersion}" in iss
    desktop = next(line for line in iss.splitlines() if "desktopicon" in line and line.strip().startswith("Name:"))
    assert "Flags: checked" in desktop
    assert "{group}\\{#AppName}" in iss
    assert "PrivilegesRequired=lowest" in iss


def test_updater_accepts_the_public_installer_name(tmp_path):
    for name in ("TrendMinttStudio-Setup-0.8.0.exe", "TMI-Studio-Setup-0.7.0.exe"):
        (tmp_path / name).write_bytes(b"x")
    found = updater.check("0.6.0", tmp_path)
    assert found["available"] and found["file"] == "TrendMinttStudio-Setup-0.8.0.exe"
    assert updater.validate_installer("TrendMinttStudio-Setup-0.8.0.exe", tmp_path, "0.6.0").name.endswith(".exe")
