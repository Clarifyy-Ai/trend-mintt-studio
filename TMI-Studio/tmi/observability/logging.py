"""JSON structured logging with secret redaction and rotating files.

Every record is passed through ``tmi.redact.redact`` together with the
current known secret values supplied by registered provider callables.
structlog is used when installed; otherwise plain stdlib loggers work the same.
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterable

from tmi.redact import redact

try:  # optional dependency
    import structlog  # type: ignore
except Exception:  # pragma: no cover
    structlog = None

LOGGER_NAME = "tmi"
_lock = threading.RLock()
_providers: list[Callable[[], Iterable[str]]] = []
_state: dict[str, Any] = {"dir": None, "handler": None}


def register_secret_provider(provider: Callable[[], Iterable[str]]) -> None:
    """Register a callable returning the currently known secret values."""
    with _lock:
        if provider not in _providers:
            _providers.append(provider)


def clear_secret_providers() -> None:
    with _lock:
        _providers.clear()


def known_secrets() -> list[str]:
    out: list[str] = []
    for provider in list(_providers):
        try:
            out.extend(str(s) for s in (provider() or []) if s)
        except Exception:
            continue
    return out


def scrub(value: Any, secrets: list[str] | None = None) -> Any:
    """Recursively redact strings inside dicts/lists."""
    secrets = known_secrets() if secrets is None else secrets
    if isinstance(value, str):
        return redact(value, secrets)
    if isinstance(value, dict):
        return {str(k): scrub(v, secrets) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [scrub(v, secrets) for v in value]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return redact(str(value), secrets)


_RESERVED = set(vars(logging.makeLogRecord({}))) | {"message", "asctime"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        secrets = known_secrets()
        msg = record.msg
        if isinstance(msg, dict):  # structlog event dict
            payload = dict(msg)
        else:
            payload = {"event": record.getMessage()}
        payload.setdefault("level", record.levelname.lower())
        payload.setdefault("logger", record.name)
        payload.setdefault(
            "ts",
            time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)) + f".{int(record.msecs):03d}Z",
        )
        for key, val in record.__dict__.items():
            if key not in _RESERVED and not key.startswith("_"):
                payload.setdefault(key, val)
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(scrub(payload, secrets), ensure_ascii=False, default=str)


def configure(data_dir: str | Path, *, level: int = logging.INFO,
              max_bytes: int = 5 * 1024 * 1024, backup_count: int = 5) -> Path:
    """Idempotently attach a rotating JSON handler under <data_dir>/logs."""
    log_dir = Path(data_dir) / "logs"
    with _lock:
        root = logging.getLogger(LOGGER_NAME)
        if _state["handler"] is not None and _state["dir"] == log_dir:
            return log_dir
        if _state["handler"] is not None:
            root.removeHandler(_state["handler"])
            _state["handler"].close()
        log_dir.mkdir(parents=True, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(
            log_dir / "tmi.jsonl", maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8")
        handler.setFormatter(JsonFormatter())
        root.addHandler(handler)
        root.setLevel(level)
        _state.update(dir=log_dir, handler=handler)
    if structlog is not None:
        structlog.configure(
            processors=[structlog.contextvars.merge_contextvars,
                        structlog.processors.add_log_level,
                        structlog.stdlib.render_to_log_kwargs],
            logger_factory=structlog.stdlib.LoggerFactory(),
            wrapper_class=structlog.stdlib.BoundLogger,
            cache_logger_on_first_use=False,
        )
    return log_dir


def shutdown() -> None:
    with _lock:
        h = _state["handler"]
        if h is not None:
            logging.getLogger(LOGGER_NAME).removeHandler(h)
            h.close()
        _state.update(dir=None, handler=None)


def get_logger(name: str = "") -> Any:
    full = f"{LOGGER_NAME}.{name}" if name else LOGGER_NAME
    if structlog is not None and _state["handler"] is not None:
        return structlog.get_logger(full)
    return logging.getLogger(full)


def current_log_dir() -> Path | None:
    return _state["dir"]


def recent_errors(log_dir: str | Path | None = None, *, limit: int = 20,
                  levels: tuple[str, ...] = ("error", "critical", "exception"),
                  max_bytes: int = 512 * 1024) -> list[dict]:
    """Newest-first error records from the structured JSON log (current file + first rotation).
    Only the tail of each file is read; every value is scrubbed of known secrets."""
    base = Path(log_dir) if log_dir else _state["dir"]
    if not base:
        return []
    out: list[dict] = []
    secrets = known_secrets()
    for name in ("tmi.jsonl", "tmi.jsonl.1"):
        path = base / name
        try:
            size = path.stat().st_size
            with path.open("rb") as fh:
                fh.seek(max(0, size - max_bytes))
                lines = fh.read().decode("utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in reversed(lines):
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict) or str(rec.get("level", "")).lower() not in levels:
                continue
            exc = str(rec.get("exc") or "")
            out.append(scrub({"ts": rec.get("ts"), "level": rec.get("level"), "logger": rec.get("logger"),
                              "event": str(rec.get("event", ""))[:500],
                              "exc": exc.strip().splitlines()[-1][:300] if exc else ""}, secrets))
            if len(out) >= limit:
                return out
    return out
