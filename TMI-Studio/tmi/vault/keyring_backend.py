"""Non-Windows OS store through the optional `keyring` package."""

from __future__ import annotations

import keyring  # ImportError here selects the .env fallback
import keyring.errors

from tmi.vault.base import Vault

_INDEX = "__names__"


class KeyringBackend(Vault):
    def __init__(self, service: str) -> None:
        self.service = service

    def get(self, name: str) -> str | None:
        return keyring.get_password(self.service, name)

    def set(self, name: str, value: str) -> None:
        keyring.set_password(self.service, name, value)
        keyring.set_password(self.service, _INDEX, ",".join(sorted(set(self.list_names()) | {name})))

    def delete(self, name: str) -> None:
        try:
            keyring.delete_password(self.service, name)
        except keyring.errors.PasswordDeleteError:
            pass
        keyring.set_password(self.service, _INDEX, ",".join(sorted(set(self.list_names()) - {name})))

    def list_names(self) -> list[str]:
        raw = keyring.get_password(self.service, _INDEX) or ""
        return [n for n in raw.split(",") if n]
