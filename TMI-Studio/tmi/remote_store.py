"""Optional Supabase document sync. SQLite stays the local database.

`mode` is off, sync, or primary.
- off: nothing leaves the computer.
- sync: local rows are written first; a copy of named JSON records is pushed when the network works.
- primary: a read tries Supabase first and uses the local copy when the network fails.

This is not a replacement for every SQLite table. Episode files and media stay on disk.
The SQL in supabase/schema.sql is the server-side table and the RLS notes.
"""

from __future__ import annotations

import json
from pathlib import Path


class RemoteStore:
    def __init__(self, settings, transport=None):
        self.settings = settings
        self.transport = transport
        self.mode = (getattr(settings, "supabase_mode", None) or "off").strip().lower()
        if self.mode not in ("off", "sync", "primary"):
            self.mode = "off"

    @property
    def configured(self) -> bool:
        url = (getattr(self.settings, "supabase_url", "") or "").strip()
        key = self.settings.key("SUPABASE_KEY") if hasattr(self.settings, "key") else ""
        return url.startswith("https://") and url.endswith(".supabase.co") and bool(key)

    def _headers(self) -> dict:
        key = self.settings.key("SUPABASE_KEY")
        return {"apikey": key, "Authorization": "Bearer " + key,
                "Content-Type": "application/json", "Prefer": "resolution=merge-duplicates"}

    def push(self, table: str, row: dict) -> dict:
        if self.mode == "off" or not self.configured:
            return {"ok": True, "stored": "local", "detail": "Supabase is off. The row stays in SQLite."}
        if self.transport is None:
            return {"ok": False, "stored": "local", "detail": "No HTTP transport configured."}
        url = self.settings.supabase_url.rstrip("/") + f"/rest/v1/{table}"
        try:
            response = self.transport("POST", url, self._headers(), json.dumps(row).encode("utf-8"), 20)
        except Exception:
            return {"ok": False, "stored": "local", "detail": "Supabase could not be reached. Local SQLite was kept."}
        if getattr(response, "status", 0) not in (200, 201, 204):
            return {"ok": False, "stored": "local",
                    "detail": f"Supabase returned HTTP {getattr(response, 'status', 0)}. Local SQLite was kept."}
        return {"ok": True, "stored": "local+supabase", "detail": "Copied to Supabase. SQLite still has the row."}

    def pull(self, table: str, key: str) -> dict | None:
        if self.mode != "primary" or not self.configured or self.transport is None:
            return None
        url = self.settings.supabase_url.rstrip("/") + f"/rest/v1/{table}?key=eq.{key}&select=value"
        try:
            response = self.transport("GET", url, self._headers(), None, 20)
        except Exception:
            return None
        if getattr(response, "status", 0) != 200:
            return None
        try:
            rows = json.loads(response.body.decode("utf-8") or "[]")
        except ValueError:
            return None
        if isinstance(rows, list) and rows and isinstance(rows[0], dict):
            return rows[0]
        return None


def snapshot_path(data_dir: Path) -> Path:
    return Path(data_dir) / "remote_snapshot.json"
