"""Write-through dicts over the ``records`` table.

``collection(namespace, persist)`` returns a plain in-memory dict when persist is false (the default
for unit use) or a PersistentDict that loads the namespace and writes every set/delete to SQLite.
Values mutated in place must be flushed with ``.save(key)``; plain dicts accept save() as a no-op.
"""

from __future__ import annotations

import time
from typing import Any, Callable

from tmi.store.models import Record


class MemDict(dict):
    def save(self, key: Any) -> None:  # noqa: D401 - no-op for the in-memory flavour
        return None


class PersistentDict(dict):
    def __init__(self, namespace: str, *, url: str | None = None,
                 encode: Callable[[Any], Any] | None = None, decode: Callable[[Any], Any] | None = None):
        super().__init__()
        from tmi.store import session_scope

        self.namespace, self.url = namespace, url
        self._encode = encode or (lambda v: v)
        self._decode = decode or (lambda v: v)
        with session_scope(url) as s:
            for row in s.query(Record).filter(Record.namespace == namespace).order_by(Record.created_at):
                dict.__setitem__(self, row.key, self._decode(row.data))

    def __setitem__(self, key, value) -> None:
        dict.__setitem__(self, key, value)
        self.save(key)

    def __delitem__(self, key) -> None:
        dict.__delitem__(self, key)
        from tmi.store import session_scope

        with session_scope(self.url) as s:
            s.query(Record).filter(Record.namespace == self.namespace, Record.key == str(key)).delete()

    def pop(self, key, *default):
        if key in self:
            value = dict.__getitem__(self, key)
            del self[key]
            return value
        if default:
            return default[0]
        raise KeyError(key)

    def setdefault(self, key, default=None):
        if key not in self:
            self[key] = default
        return dict.__getitem__(self, key)

    def save(self, key) -> None:
        from tmi.store import session_scope

        data = self._encode(dict.__getitem__(self, key))
        now = time.time()
        with session_scope(self.url) as s:
            row = s.get(Record, (self.namespace, str(key)))
            if row is None:
                s.add(Record(namespace=self.namespace, key=str(key), data=data, created_at=now, updated_at=now))
            else:
                row.data, row.updated_at = data, now


def collection(namespace: str, persist: bool = False, **kw) -> dict:
    return PersistentDict(namespace, **kw) if persist else MemDict()
