"""Vault interface plus the in-memory and .env fallback backends."""

from __future__ import annotations

from pathlib import Path


class Vault:
    """get/set/delete/list_names over secret names. Values never appear in repr."""

    #: True when values are stored outside the .env file.
    external = True

    def get(self, name: str) -> str | None:
        raise NotImplementedError

    def set(self, name: str, value: str) -> None:
        raise NotImplementedError

    def delete(self, name: str) -> None:
        raise NotImplementedError

    def list_names(self) -> list[str]:
        raise NotImplementedError

    def __repr__(self) -> str:
        return f"<{type(self).__name__}>"


class MemoryBackend(Vault):
    def __init__(self) -> None:
        self._data: dict[str, str] = {}

    def get(self, name: str) -> str | None:
        return self._data.get(name)

    def set(self, name: str, value: str) -> None:
        self._data[name] = value

    def delete(self, name: str) -> None:
        self._data.pop(name, None)

    def list_names(self) -> list[str]:
        return sorted(self._data)


class EnvFileBackend(Vault):
    """Legacy fallback: secrets remain in the plaintext .env file."""

    external = False

    def __init__(self, path: Path | None) -> None:
        self.path = Path(path) if path else None

    def _read(self) -> dict[str, str]:
        from tmi.config import parse_env_text

        if self.path and self.path.is_file():
            return parse_env_text(self.path.read_text(encoding="utf-8"))
        return {}

    def get(self, name: str) -> str | None:
        return self._read().get(name) or None

    def set(self, name: str, value: str) -> None:
        from tmi.config import write_env_file

        if not self.path:
            raise ValueError("No local settings file is configured")
        write_env_file(self.path, {name: value})

    def delete(self, name: str) -> None:
        if self.path and self.path.is_file():
            self.set(name, "")

    def list_names(self) -> list[str]:
        return sorted(k for k, v in self._read().items() if v)
