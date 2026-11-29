"""Secret vault: provider keys live in the OS credential store, not in plaintext .env."""

from __future__ import annotations

import os
import sys
import warnings
from pathlib import Path

from tmi.vault.base import EnvFileBackend, MemoryBackend, Vault

SERVICE = "TrendMinttStudio"

__all__ = ["Vault", "MemoryBackend", "EnvFileBackend", "SERVICE", "default_vault", "platform_vault",
           "reset_memory_vaults"]

_MEMORY_VAULTS: dict[str, MemoryBackend] = {}


def _testing() -> bool:
    return "pytest" in sys.modules or bool(os.environ.get("PYTEST_CURRENT_TEST"))


def platform_vault(service: str = SERVICE, env_path: Path | None = None) -> Vault:
    """The real OS store for this platform, or the .env fallback with a warning."""
    if sys.platform == "win32":
        from tmi.vault.windows import WindowsCredentialBackend

        return WindowsCredentialBackend(service)
    try:
        from tmi.vault.keyring_backend import KeyringBackend

        return KeyringBackend(service)
    except ImportError:
        warnings.warn("No OS credential store available; secrets stay in the .env file",
                      RuntimeWarning, stacklevel=2)
        return EnvFileBackend(env_path)


def default_vault(env_path: Path | None = None) -> Vault:
    """Pick the vault. TMI_VAULT=memory (or running under pytest) gives a hermetic
    in-memory store per settings file; TMI_VAULT=env keeps the old .env behaviour."""
    choice = os.environ.get("TMI_VAULT", "").strip().lower()
    if choice == "memory" or (not choice and _testing()):
        key = str(Path(env_path).resolve()) if env_path else ""
        return _MEMORY_VAULTS.setdefault(key, MemoryBackend())
    if choice == "env":
        return EnvFileBackend(env_path)
    return platform_vault(env_path=env_path)


def reset_memory_vaults() -> None:
    _MEMORY_VAULTS.clear()
