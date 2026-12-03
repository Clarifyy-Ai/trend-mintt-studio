"""Backup, restore, integrity checks, maintenance and status for every database under the data dir.

Backup  ``<data_dir>/backups/tmi-backup-<UTC yyyymmdd-hhmmss>-<kind>.zip`` holding
          manifest.json             format, app version, created_at, kind, every entry with size + SHA-256,
                                    integrity result and schema versions of each database copy
          databases/<rel path>      online copy of each SQLite file (sqlite3 backup API: consistent while
                                    the app is writing; WAL contents included; stored in rollback mode)
          files/<rel path>          the JSON stores (schedules, budgets, routines, connectors, ...)
          vault_references.json     NAMES of the secrets the vault holds and which provider keys are set;
                                    never a value. Known secret values are redacted from JSON copies.
Restore verify (zip, manifest, every checksum, ``PRAGMA integrity_check`` of every database copy) ->
        pre-restore safety backup of the current data -> copy each database back with the backup API
        (works while the app holds the files open) -> write the JSON files atomically -> bring schemas
        to head. A backup that fails verification is refused before anything is changed.
Retention (scheduled backups only): newest per day for 7 days + newest per ISO week for 4 weeks.
        Manual backups are never deleted automatically; the 5 newest pre-restore backups are kept.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

from tmi.db_core.connection import connect
from tmi.db_core.migrations import migrate_all, versions
from tmi.db_core.schemas import ALL_SETS, APP_DB, CONSOLIDATED, MANAGED, OTHER

log = logging.getLogger(__name__)

FORMAT = 1
BACKUP_DIR = "backups"
KINDS = ("manual", "scheduled", "pre-restore")
NAME_RE = re.compile(r"^tmi-backup-(\d{8}-\d{6})(?:-\d+)?-(manual|scheduled|pre-restore)\.zip$")
JSON_GLOBS = ("*.json", "routines/*.json", "auto_runs/*.json", "code_workspace/*.json",
              "desktop_operator/*.json", "chat_context/*.json")
MAX_JSON_BYTES = 20 * 1024 * 1024
SKIP_DIRS = {BACKUP_DIR, "media", "episodes", "browser_profile", "logs", "library/blobs"}
KEEP_DAILY, KEEP_WEEKLY, KEEP_PRE_RESTORE = 7, 4, 5


class BackupError(RuntimeError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def backups_dir(data_dir) -> Path:
    return Path(data_dir) / BACKUP_DIR


# ------------------------------------------------------------------ discovery
def database_files(data_dir) -> list[str]:
    """Relative paths of the SQLite files to protect (known files first, then any other *.db)."""
    base = Path(data_dir)
    known = [rel for rel in (*MANAGED, *OTHER) if (base / rel).is_file()]
    extra = []
    if base.is_dir():
        for p in sorted({*base.glob("*.db"), *base.glob("*/*.db")}):
            rel = p.relative_to(base).as_posix()
            if rel in known or rel.split("/")[0] in SKIP_DIRS or rel in CONSOLIDATED:
                continue
            extra.append(rel)
    return known + extra


def json_files(data_dir) -> list[str]:
    base = Path(data_dir)
    out: set[str] = set()
    if base.is_dir():
        for pattern in JSON_GLOBS:
            for p in base.glob(pattern):
                if p.is_file() and not p.name.startswith(".") and p.stat().st_size <= MAX_JSON_BYTES:
                    out.add(p.relative_to(base).as_posix())
    return sorted(out)


def vault_references(settings=None) -> dict:
    """Names only: which secrets exist. Values are never read here."""
    names: list[str] = []
    backend = ""
    vault = getattr(settings, "vault", None)
    if vault is not None:
        backend = type(vault).__name__
        try:
            names = sorted(str(n) for n in vault.list_names())
        except Exception:  # noqa: BLE001 - an unavailable vault never blocks a backup
            names = []
    keys_set: dict[str, bool] = {}
    if settings is not None and hasattr(settings, "key_set"):
        try:
            from tmi.config import KEY_NAMES
            keys_set = {k: bool(settings.key_set(k)) for k in KEY_NAMES}
        except Exception:  # noqa: BLE001
            keys_set = {}
    return {"backend": backend, "secret_names": names, "provider_keys_set": keys_set,
            "note": "Secret values are never exported. After restoring on another machine, enter the keys "
                    "again in Settings; they are stored in the OS credential vault."}


# ------------------------------------------------------------------ helpers
def _check(conn: sqlite3.Connection, full: bool) -> str:
    rows = conn.execute("PRAGMA integrity_check" if full else "PRAGMA quick_check").fetchall()
    text = "; ".join(str(r[0]) for r in rows[:5])
    return "ok" if text == "ok" else text[:300]


def _copy_db(src_path: Path, dst_path: Path) -> dict:
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    src = connect(src_path, readonly=True, shared=True, row_factory=None)
    try:
        dst = sqlite3.connect(str(dst_path))
        try:
            src.backup(dst)
            dst.execute("PRAGMA journal_mode=DELETE")  # a self-contained single file inside the zip
            integrity = _check(dst, full=True)
            vers = versions(dst)
            try:
                alembic = dst.execute("SELECT version_num FROM alembic_version").fetchone()
                if alembic:
                    vers["alembic"] = alembic[0]
            except sqlite3.Error:
                pass
        finally:
            dst.close()
    finally:
        src.close()
    return {"integrity": integrity, "versions": vers}


def _redact_text(text: str, secrets: Iterable[str]) -> tuple[str, int]:
    n = 0
    for s in secrets:
        if not s or len(s) < 8:
            continue
        for form in {s, json.dumps(s)[1:-1]}:
            if form in text:
                n += text.count(form)
                text = text.replace(form, "[redacted]")
    return text, n


def _safe_rel(rel: str) -> str:
    p = PurePosixPath(rel)
    if p.is_absolute() or ".." in p.parts or not p.parts or ":" in rel or "\\" in rel:
        raise BackupError(f"unsafe path in backup: {rel!r}")
    return p.as_posix()


def _audit(data_dir, action: str, detail: dict) -> None:
    """Best effort audit row in the application DB (only if it already exists)."""
    path = Path(data_dir) / APP_DB
    if not path.is_file():
        return
    try:
        conn = connect(path, shared=True)
        try:
            with conn:
                conn.execute("INSERT INTO audit_events (ts, kind, action, actor, subject_type, subject_id, detail) "
                             "VALUES (?, 'database', ?, 'owner', 'backup', ?, ?)",
                             (_now().isoformat(timespec="seconds"), action, str(detail.get("name", "")),
                              json.dumps(detail, default=str)[:4000]))
        finally:
            conn.close()
    except sqlite3.Error:
        pass


# ------------------------------------------------------------------ backup
_backup_lock = threading.Lock()


def create_backup(data_dir, *, kind: str = "manual", secrets: Iterable[str] = (), settings=None,
                  note: str = "") -> dict:
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}")
    base = Path(data_dir)
    secrets = [s for s in secrets if s]
    with _backup_lock:
        out_dir = backups_dir(base)
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = _now().strftime("%Y%m%d-%H%M%S")
        name = f"tmi-backup-{stamp}-{kind}.zip"
        n = 1
        while (out_dir / name).exists():
            name = f"tmi-backup-{stamp}-{n}-{kind}.zip"
            n += 1
        work = Path(tempfile.mkdtemp(prefix=".tmp-", dir=out_dir))
        entries: list[dict] = []
        errors: list[str] = []
        try:
            for rel in database_files(base):
                arc = f"databases/{rel}"
                try:
                    info = _copy_db(base / rel, work / arc)
                except sqlite3.Error as e:
                    errors.append(f"{rel}: {e}")
                    continue
                raw = (work / arc).read_bytes()
                leaks = sum(1 for s in secrets if len(s) >= 8 and s.encode() in raw)
                entry = {"path": arc, "source": rel, "type": "sqlite", "size": len(raw),
                         "sha256": hashlib.sha256(raw).hexdigest(), **info}
                if leaks:
                    entry["warning"] = f"{leaks} known secret value(s) found in this database copy"
                if info["integrity"] != "ok":
                    errors.append(f"{rel}: integrity {info['integrity']}")
                entries.append(entry)
            for rel in json_files(base):
                arc = f"files/{rel}"
                try:
                    text = (base / rel).read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError) as e:
                    errors.append(f"{rel}: {e}")
                    continue
                text, redacted = _redact_text(text, secrets)
                data = text.encode("utf-8")
                (work / arc).parent.mkdir(parents=True, exist_ok=True)
                (work / arc).write_bytes(data)
                entry = {"path": arc, "source": rel, "type": "json", "size": len(data),
                         "sha256": hashlib.sha256(data).hexdigest()}
                if redacted:
                    entry["redacted"] = redacted
                entries.append(entry)
            refs = json.dumps(vault_references(settings), indent=2).encode("utf-8")
            (work / "vault_references.json").write_bytes(refs)
            entries.append({"path": "vault_references.json", "source": "", "type": "meta", "size": len(refs),
                            "sha256": hashlib.sha256(refs).hexdigest()})
            from tmi import __version__
            manifest = {"format": FORMAT, "app": "TMI Studio", "app_version": __version__, "name": name,
                        "kind": kind, "note": str(note)[:200], "created_at": _now().isoformat(timespec="seconds"),
                        "sqlite_version": sqlite3.sqlite_version, "complete": not errors, "errors": errors,
                        "entries": entries}
            tmp_zip = work / "out.zip"
            with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
                for e in entries:
                    zf.write(work / e["path"], e["path"])
                zf.writestr("manifest.json", json.dumps(manifest, indent=2))
            os.replace(tmp_zip, out_dir / name)
        finally:
            shutil.rmtree(work, ignore_errors=True)
    size = (out_dir / name).stat().st_size
    _audit(base, "backup.created", {"name": name, "kind": kind, "complete": not errors, "size": size})
    return {"name": name, "path": str(out_dir / name), "size": size, **{k: manifest[k] for k in
            ("kind", "created_at", "complete", "errors")}, "entries": len(entries)}


def _read_manifest(path: Path) -> dict:
    with zipfile.ZipFile(path) as zf:
        return json.loads(zf.read("manifest.json").decode("utf-8"))


def list_backups(data_dir) -> list[dict]:
    out = []
    d = backups_dir(data_dir)
    if not d.is_dir():
        return out
    for p in d.glob("tmi-backup-*.zip"):
        m = NAME_RE.match(p.name)
        if not m:
            continue
        item = {"name": p.name, "size": p.stat().st_size, "kind": m.group(2),
                "created_at": datetime.strptime(m.group(1), "%Y%m%d-%H%M%S").replace(tzinfo=timezone.utc)
                .isoformat(timespec="seconds")}
        try:
            man = _read_manifest(p)
            item.update({"complete": bool(man.get("complete")), "app_version": man.get("app_version"),
                         "files": [e["source"] for e in man.get("entries", []) if e.get("source")],
                         "note": man.get("note", "")})
        except (OSError, KeyError, ValueError, zipfile.BadZipFile) as e:
            item.update({"complete": False, "unreadable": str(e)[:200]})
        out.append(item)
    out.sort(key=lambda i: i["name"], reverse=True)
    return out


def resolve_backup(data_dir, name: str) -> Path:
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise BackupError("unknown backup name")
    path = (backups_dir(data_dir) / name).resolve()
    if path.parent != backups_dir(data_dir).resolve() or not path.is_file():
        raise BackupError("backup not found")
    return path


def verify_backup(path: Path | str, *, extract_to: Path | None = None) -> dict:
    """Check the zip, the manifest, every checksum and the integrity of every database copy."""
    path = Path(path)
    problems: list[str] = []
    manifest: dict = {}
    tmp = Path(tempfile.mkdtemp(prefix="tmi-verify-")) if extract_to is None else Path(extract_to)
    try:
        try:
            zf = zipfile.ZipFile(path)
        except (OSError, zipfile.BadZipFile) as e:
            return {"ok": False, "problems": [f"not a readable zip: {e}"], "manifest": {}}
        with zf:
            bad = zf.testzip()
            if bad:
                problems.append(f"corrupt zip member: {bad}")
            try:
                manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            except (KeyError, ValueError) as e:
                return {"ok": False, "problems": problems + [f"manifest missing or invalid: {e}"], "manifest": {}}
            if manifest.get("format") != FORMAT:
                problems.append(f"unsupported backup format {manifest.get('format')!r}")
            names = set(zf.namelist())
            for e in manifest.get("entries", []):
                try:
                    arc = _safe_rel(str(e.get("path", "")))
                    if e.get("type") in ("sqlite", "json"):
                        _safe_rel(str(e.get("source", "")))
                except BackupError as err:
                    problems.append(str(err))
                    continue
                if arc not in names:
                    problems.append(f"{arc}: missing from archive")
                    continue
                data = zf.read(arc)
                if hashlib.sha256(data).hexdigest() != e.get("sha256"):
                    problems.append(f"{arc}: checksum mismatch")
                    continue
                target = tmp / arc
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                if e.get("type") == "sqlite":
                    try:
                        conn = sqlite3.connect(f"file:{target.as_posix()}?mode=ro", uri=True)
                        try:
                            result = _check(conn, full=True)
                        finally:
                            conn.close()
                    except sqlite3.Error as err:
                        result = f"unreadable: {err}"
                    if result != "ok":
                        problems.append(f"{arc}: integrity check failed ({result})")
                elif e.get("type") == "json":
                    try:
                        json.loads(data.decode("utf-8"))
                    except ValueError:
                        problems.append(f"{arc}: invalid JSON")
        return {"ok": not problems, "problems": problems, "manifest": manifest}
    finally:
        if extract_to is None:
            shutil.rmtree(tmp, ignore_errors=True)


# ------------------------------------------------------------------ restore
def restore_backup(data_dir, name: str, *, secrets: Iterable[str] = (), settings=None) -> dict:
    base = Path(data_dir)
    path = resolve_backup(base, name)
    work = Path(tempfile.mkdtemp(prefix="tmi-restore-"))
    try:
        check = verify_backup(path, extract_to=work)
        if not check["ok"]:
            raise BackupError("backup failed verification; nothing was changed: " + "; ".join(check["problems"][:5]))
        safety = create_backup(base, kind="pre-restore", secrets=secrets, settings=settings,
                               note=f"automatic, before restoring {name}")
        restored: list[dict] = []
        try:
            _restore_entries(base, work, check["manifest"], restored)
        except (OSError, ValueError, sqlite3.Error) as err:
            raise BackupError(f"restore stopped after {len(restored)} file(s): {err}. The data as it was before "
                              f"the restore is saved in {safety['name']}; restore that backup to undo.") from err
        schemas = ensure_schemas(base)
        try:
            from tmi.db_core import docstore
            docstore.reset_mirrors()
        except Exception:  # noqa: BLE001
            pass
    finally:
        shutil.rmtree(work, ignore_errors=True)
    _audit(base, "backup.restored", {"name": name, "safety_backup": safety["name"], "files": len(restored)})
    return {"restored": restored, "backup": name, "safety_backup": safety["name"], "schemas": schemas,
            "restart_recommended": True}


def _restore_entries(base: Path, work: Path, manifest: dict, restored: list) -> None:
    for e in manifest.get("entries", []):
        rel = _safe_rel(e.get("source") or "") if e.get("type") in ("sqlite", "json") else ""
        if e.get("type") == "sqlite":
            src = sqlite3.connect(f"file:{(work / e['path']).as_posix()}?mode=ro", uri=True)
            try:
                dst = connect(base / rel, shared=True, row_factory=None)
                try:
                    src.backup(dst)
                    result = _check(dst, full=False)
                finally:
                    dst.close()
            finally:
                src.close()
            restored.append({"file": rel, "type": "sqlite", "integrity": result})
        elif e.get("type") == "json":
            from tmi.db_core.docstore import write_json_atomic
            write_json_atomic(base / rel, json.loads((work / e["path"]).read_text(encoding="utf-8")))
            restored.append({"file": rel, "type": "json"})


def ensure_schemas(data_dir) -> list[dict]:
    """Bring every existing managed database to the head version of this build."""
    out = []
    for rel, sets in MANAGED.items():
        p = Path(data_dir) / rel
        if not p.is_file():
            continue
        conn = connect(p, shared=True)
        try:
            out.extend({"file": rel, **r.as_dict()} for r in migrate_all(conn, sets))
        finally:
            conn.close()
    return out


# ------------------------------------------------------------------ retention
def prune_backups(data_dir, *, keep_daily: int = KEEP_DAILY, keep_weekly: int = KEEP_WEEKLY,
                  keep_pre_restore: int = KEEP_PRE_RESTORE) -> list[str]:
    items = list_backups(data_dir)
    scheduled = [i for i in items if i["kind"] == "scheduled"]  # newest first
    keep: set[str] = set()
    days: list = []
    weeks: list = []
    for i in scheduled:
        ts = datetime.fromisoformat(i["created_at"])
        day, week = ts.date(), tuple(ts.isocalendar())[:2]
        if day not in days and len(days) < keep_daily:
            days.append(day)
            keep.add(i["name"])
        if week not in weeks and len(weeks) < keep_weekly:
            weeks.append(week)
            keep.add(i["name"])
    pre = [i["name"] for i in items if i["kind"] == "pre-restore"]
    doomed = [i["name"] for i in scheduled if i["name"] not in keep] + pre[keep_pre_restore:]
    deleted = []
    for name in doomed:
        try:
            (backups_dir(data_dir) / name).unlink()
            deleted.append(name)
        except OSError as e:
            log.warning("could not delete old backup %s: %s", name, e)
    return deleted


# ------------------------------------------------------------------ integrity / maintenance / status
def integrity_check(data_dir, *, full: bool = False) -> list[dict]:
    out = []
    base = Path(data_dir)
    for rel in database_files(base):
        item: dict[str, Any] = {"file": rel}
        try:
            conn = connect(base / rel, readonly=True, shared=True, row_factory=None)
            try:
                item["integrity"] = _check(conn, full)
                item["foreign_key_violations"] = len(conn.execute("PRAGMA foreign_key_check").fetchall())
            finally:
                conn.close()
        except sqlite3.Error as e:
            item["integrity"] = f"unreadable: {e}"[:300]
        out.append(item)
    return out


def maintenance(data_dir, *, vacuum: bool = False) -> dict:
    """PRAGMA optimize + WAL checkpoint (and VACUUM if asked) on every writable database."""
    base = Path(data_dir)
    results = []
    for rel in database_files(base):
        if rel in OTHER and rel != "tmi.db":
            continue  # legacy files stay untouched
        p = base / rel
        before = _file_bytes(p)
        item: dict[str, Any] = {"file": rel, "bytes_before": before}
        try:
            conn = connect(p, shared=True, row_factory=None, isolation_level=None)
            try:
                conn.execute("PRAGMA optimize")
                if vacuum:
                    conn.execute("VACUUM")
                ck = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                item["checkpoint"] = {"busy": ck[0], "log_frames": ck[1], "checkpointed": ck[2]} if ck else {}
                item["integrity"] = _check(conn, full=False)
            finally:
                conn.close()
        except sqlite3.Error as e:
            item["error"] = str(e)[:300]
        item["bytes_after"] = _file_bytes(p)
        results.append(item)
    _audit(base, "database.maintenance", {"vacuum": vacuum, "files": len(results)})
    return {"vacuum": vacuum, "databases": results}


def _file_bytes(p: Path) -> int:
    total = 0
    for suffix in ("", "-wal"):
        q = p.with_name(p.name + suffix)
        if q.is_file():
            total += q.stat().st_size
    return total


def status(data_dir, *, integrity: str = "quick") -> dict:
    base = Path(data_dir)
    dbs = []
    for rel in sorted(set(database_files(base)) | set(MANAGED)):
        p = base / rel
        item: dict[str, Any] = {"file": rel, "exists": p.is_file(),
                                "role": "managed" if rel in MANAGED else ("other" if rel in OTHER else "unknown"),
                                "description": OTHER.get(rel, "")}
        if not p.is_file():
            dbs.append(item)
            continue
        item["size_bytes"] = p.stat().st_size
        wal = p.with_name(p.name + "-wal")
        item["wal_bytes"] = wal.stat().st_size if wal.is_file() else 0
        try:
            conn = connect(p, readonly=True, shared=True, row_factory=None)
            try:
                item["journal_mode"] = conn.execute("PRAGMA journal_mode").fetchone()[0]
                found = versions(conn)
                comps = {}
                for s in MANAGED.get(rel, ()):
                    cur = found.get(s.component, 0)
                    comps[s.component] = {"version": cur, "head": s.head,
                                          "state": "current" if cur == s.head else ("ahead" if cur > s.head
                                                                                    else "pending")}
                for comp, cur in found.items():
                    if comp not in comps:
                        head = ALL_SETS[comp].head if comp in ALL_SETS else None
                        comps[comp] = {"version": cur, "head": head, "state": "unknown" if head is None else
                                       ("current" if cur == head else ("ahead" if cur > head else "pending"))}
                item["components"] = comps
                if rel == "tmi.db":
                    try:
                        row = conn.execute("SELECT version_num FROM alembic_version").fetchone()
                        item["alembic_revision"] = row[0] if row else None
                    except sqlite3.Error:
                        item["alembic_revision"] = None
                if integrity in ("quick", "full"):
                    item["integrity"] = _check(conn, full=integrity == "full")
            finally:
                conn.close()
        except sqlite3.Error as e:
            item["integrity"] = f"unreadable: {e}"[:300]
        dbs.append(item)
    legacy = []
    for rel, target in CONSOLIDATED.items():
        for p in sorted(base.glob(rel + "*")) if base.is_dir() else []:
            if p.name.endswith(("-wal", "-shm")):
                continue
            legacy.append({"file": p.name, "consolidated_into": f"{APP_DB} ({target})",
                           "state": "retired backup" if ".migrated.bak" in p.name else "pending import"})
    items = list_backups(base)
    latest = items[0] if items else None
    return {
        "engine": "SQLite", "sqlite_version": sqlite3.sqlite_version, "data_dir": str(base),
        "application_db": APP_DB, "databases": dbs, "legacy_files": legacy,
        "json_files": json_files(base),
        "backups": {"dir": str(backups_dir(base)), "count": len(items), "latest": latest,
                    "retention": {"daily": KEEP_DAILY, "weekly": KEEP_WEEKLY, "pre_restore": KEEP_PRE_RESTORE}},
    }


# ------------------------------------------------------------------ scheduled backups
class BackupScheduler:
    """Daily backup thread: checks hourly; makes a scheduled backup when the newest is > ~1 day old,
    then applies retention. ``TMI_AUTO_BACKUP=0`` disables it."""

    def __init__(self, data_dir, *, secrets=lambda: [], settings=None, initial_delay: float = 600.0,
                 check_every: float = 3600.0, max_age: timedelta = timedelta(hours=23)):
        self.data_dir = Path(data_dir)
        self.secrets = secrets
        self.settings = settings
        self.initial_delay = initial_delay
        self.check_every = check_every
        self.max_age = max_age
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.last_result: dict | None = None
        self.last_error = ""

    @staticmethod
    def enabled() -> bool:
        return os.environ.get("TMI_AUTO_BACKUP", "1").strip().lower() not in ("0", "false", "no", "off")

    def due(self) -> bool:
        latest = next((i for i in list_backups(self.data_dir) if i["kind"] == "scheduled"), None)
        if latest is None:
            return True
        return _now() - datetime.fromisoformat(latest["created_at"]) >= self.max_age

    def run_once(self, *, force: bool = False) -> dict | None:
        if not force and not self.due():
            return None
        try:
            result = create_backup(self.data_dir, kind="scheduled", secrets=self.secrets(), settings=self.settings)
            result["pruned"] = prune_backups(self.data_dir)
            self.last_result, self.last_error = result, ""
            return result
        except Exception as e:  # noqa: BLE001 - never let the thread die
            self.last_error = f"{type(e).__name__}: {e}"[:300]
            log.exception("scheduled backup failed")
            return None

    def _loop(self) -> None:
        if self._stop.wait(self.initial_delay):
            return
        while not self._stop.is_set():
            self.run_once()
            if self._stop.wait(self.check_every):
                return

    def start(self) -> bool:
        if not self.enabled() or (self._thread and self._thread.is_alive()):
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="tmi-db-backup", daemon=True)
        self._thread.start()
        return True

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)

    def info(self) -> dict:
        return {"enabled": self.enabled(), "running": bool(self._thread and self._thread.is_alive()),
                "max_age_hours": round(self.max_age.total_seconds() / 3600, 1), "last_error": self.last_error,
                "last_backup": (self.last_result or {}).get("name")}


__all__ = ["BackupError", "BackupScheduler", "create_backup", "database_files", "ensure_schemas",
           "integrity_check", "json_files", "list_backups", "maintenance", "prune_backups", "resolve_backup",
           "restore_backup", "status", "verify_backup", "vault_references"]
