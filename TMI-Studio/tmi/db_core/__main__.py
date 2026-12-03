"""Command line: ``python -m tmi.db_core <command>`` (uses TMI_DATA_DIR or the normal data dir).

    status [--integrity none|quick|full]   files, sizes, schema versions, integrity, backups
    migrate [--dry-run]                    bring every managed database to head (dry run rolls back)
    backup [--note TEXT]                   make a manual backup zip
    list                                   list backups
    verify NAME                            check a backup's checksums and database integrity
    restore NAME --yes                     restore (a pre-restore safety backup is made first)
    maintenance [--vacuum]                 PRAGMA optimize + WAL checkpoint (+ VACUUM)
Run it while the app is closed for restore/maintenance when possible.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from tmi.db_core import backup
from tmi.db_core.connection import connect
from tmi.db_core.migrations import migrate_all
from tmi.db_core.schemas import MANAGED


def main(argv: list[str] | None = None) -> int:
    from tmi.paths import data_dir

    ap = argparse.ArgumentParser(prog="python -m tmi.db_core")
    ap.add_argument("--data-dir", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)
    st = sub.add_parser("status")
    st.add_argument("--integrity", default="quick", choices=("none", "quick", "full"))
    mg = sub.add_parser("migrate")
    mg.add_argument("--dry-run", action="store_true")
    bk = sub.add_parser("backup")
    bk.add_argument("--note", default="")
    sub.add_parser("list")
    vf = sub.add_parser("verify")
    vf.add_argument("name")
    rs = sub.add_parser("restore")
    rs.add_argument("name")
    rs.add_argument("--yes", action="store_true")
    mt = sub.add_parser("maintenance")
    mt.add_argument("--vacuum", action="store_true")
    a = ap.parse_args(argv)
    base = Path(a.data_dir) if a.data_dir else data_dir()

    if a.cmd == "status":
        out = backup.status(base, integrity=a.integrity)
    elif a.cmd == "migrate":
        out = []
        for rel, sets in MANAGED.items():
            p = base / rel
            if not p.is_file():
                continue
            conn = connect(p, shared=True)
            try:
                out += [{"file": rel, **r.as_dict()} for r in migrate_all(conn, sets, dry_run=a.dry_run)]
            finally:
                conn.close()
    elif a.cmd == "backup":
        out = backup.create_backup(base, kind="manual", note=a.note)
    elif a.cmd == "list":
        out = backup.list_backups(base)
    elif a.cmd == "verify":
        out = backup.verify_backup(backup.resolve_backup(base, a.name))
        out.pop("manifest", None)
    elif a.cmd == "restore":
        if not a.yes:
            print("Refusing to restore without --yes (a pre-restore safety backup is made first).")
            return 2
        out = backup.restore_backup(base, a.name)
    else:
        out = backup.maintenance(base, vacuum=a.vacuum)
    print(json.dumps(out, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
