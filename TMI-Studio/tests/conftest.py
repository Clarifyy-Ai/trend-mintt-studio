"""Shared pytest fixtures."""

import os

import pytest

try:
    from tmi.config import KEY_NAMES as _KEY_NAMES
except Exception:  # pragma: no cover - keep hermeticity even if config import breaks
    _KEY_NAMES = ()


@pytest.fixture(autouse=True)
def _hermetic_env(monkeypatch, tmp_path_factory):
    """Strip TMI_* and provider key variables so the developer's shell cannot leak into tests.

    Also point TMI_DATA_DIR at a per-test temp dir so nothing reads the real
    %LOCALAPPDATA% data folder. Tests may override it with their own setenv.
    """
    for name in list(os.environ):
        if name.upper().startswith("TMI_") or name in _KEY_NAMES:
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TMI_DATA_DIR", str(tmp_path_factory.mktemp("tmi_data")))
    yield
