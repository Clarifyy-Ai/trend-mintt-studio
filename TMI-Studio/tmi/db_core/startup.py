"""Open-time database safety: keep a corrupt file, and copy a database before an upgrade."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

from tmi.db_core.migrations import current_version
from tmi.db_core.schemas import APP_DB_COMPONENTS


def schema_is_behind(conn: sqlite3.Connection) -> bool:
    """True when this file already has a schema version and a newer migration exists.

    A brand-new file is version 0. That is not an upgrade of user data, so it does not
    trigger a backup.
    """
    for component in APP_DB_COMPONENTS:
        current = current_version(conn, component.component)
        if 0 < current < component.head:
            return True
    return False


def quarantine_if_corrupt(path: Path) -> Path | None:
    """If ``path`` is not a readable SQLite file, rename it aside and return the new path.

    The bytes are not deleted. A missing file is a first run, not corruption.
    """
    if not path.is_file() or path.stat().st_size == 0:
        return None
    try:
        uri = "file:" + path.resolve().as_posix() + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=2)
        try:
            row = conn.execute("PRAGMA quick_check").fetchone()
        finally:
            conn.close()
        if row and str(row[0]) == "ok":
            return None
        reason = str(row[0]) if row else "no result"
    except sqlite3.Error as exc:
        reason = str(exc)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = path.with_name(f"{path.name}.corrupt-{stamp}")
    path.replace(dest)
    for suffix in ("-wal", "-shm"):
        side = Path(str(path) + suffix)
        if side.is_file():
            side.replace(Path(str(dest) + suffix))
    note = path.with_name(f"{path.name}.corrupt-{stamp}.txt")
    note.write_text(
        "SQLite quick_check failed. The original file was renamed and was not deleted.\n"
        f"reason: {reason[:500]}\n"
        "A new empty database will be created so the app can open. "
        "Restore a backup from the backups folder if you need the old data.\n",
        encoding="utf-8",
    )
    return dest
