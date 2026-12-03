"""Database core: one connection factory, versioned migrations, JSON documents, backup/restore.

Why SQLite: TMI Studio is a single-user desktop app. SQLite is embedded (no server to install,
start, secure or upgrade), stores each database in one file under the user's data dir, is
transactional (ACID) and, in WAL mode, lets the UI read while background jobs write. Its online
backup API gives consistent copies while the app runs. A client/server database (PostgreSQL) would add
a service, credentials and a network port for no benefit at one user. If a multi-user/server edition
is ever needed, the stores talk SQL through small classes, so a PostgreSQL adapter can be added behind
the same public APIs (see docs/DATABASE.md, "Future: PostgreSQL").
"""

from tmi.db_core.connection import BUSY_TIMEOUT_MS, ThreadLocalConnections, apply_pragmas, connect
from tmi.db_core.migrations import (DowngradeRefused, Migration, MigrationError, MigrationResult, MigrationSet,
                                    current_version, migrate, migrate_all, versions)
from tmi.db_core.schemas import APP_DB, APP_DB_COMPONENTS, MANAGED
from tmi.db_core.docstore import DocStore, app_db_path, docstore_for, ensure_app_schema

__all__ = ["APP_DB", "APP_DB_COMPONENTS", "BUSY_TIMEOUT_MS", "DocStore", "DowngradeRefused", "MANAGED", "Migration",
           "MigrationError", "MigrationResult", "MigrationSet", "ThreadLocalConnections", "app_db_path",
           "apply_pragmas", "connect", "current_version", "docstore_for", "ensure_app_schema", "migrate",
           "migrate_all", "versions"]
