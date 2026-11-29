"""In-process counters/histograms with a Prometheus text renderer."""

from __future__ import annotations

import math
import re
import threading
from typing import Iterable

_lock = threading.Lock()
_registry: dict[str, "_Metric"] = {}
DEFAULT_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60)
_NAME = re.compile(r"^[a-zA-Z_:][a-zA-Z0-9_:]*$")
CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"


def _key(labels: dict[str, str]) -> tuple:
    return tuple(sorted((str(k), str(v)) for k, v in labels.items()))


def _esc(v: str) -> str:
    return v.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _fmt_labels(pairs: Iterable[tuple[str, str]]) -> str:
    pairs = list(pairs)
    if not pairs:
        return ""
    return "{" + ",".join(f'{k}="{_esc(v)}"' for k, v in pairs) + "}"


def _num(v: float) -> str:
    v = float(v)
    if math.isinf(v):
        return "+Inf" if v > 0 else "-Inf"
    return str(int(v)) if v.is_integer() else repr(v)


class _Metric:
    type = ""

    def __init__(self, name: str, help: str):
        if not _NAME.match(name):
            raise ValueError(f"invalid metric name: {name}")
        self.name, self.help = name, help
        self._lock = threading.Lock()


class Counter(_Metric):
    type = "counter"

    def __init__(self, name, help):
        super().__init__(name, help)
        self.values: dict[tuple, float] = {}

    def inc(self, amount: float = 1.0, **labels: str) -> None:
        if amount < 0:
            raise ValueError("counter can only increase")
        with self._lock:
            k = _key(labels)
            self.values[k] = self.values.get(k, 0.0) + amount

    def value(self, **labels) -> float:
        return self.values.get(_key(labels), 0.0)

    def render(self) -> list[str]:
        with self._lock:
            return [f"{self.name}{_fmt_labels(k)} {_num(v)}" for k, v in sorted(self.values.items())]


class Histogram(_Metric):
    type = "histogram"

    def __init__(self, name, help, buckets=DEFAULT_BUCKETS):
        super().__init__(name, help)
        self.buckets = tuple(sorted(float(b) for b in buckets))
        self.series: dict[tuple, list] = {}  # key -> [bucket_counts, sum, count]

    def observe(self, value: float, **labels: str) -> None:
        with self._lock:
            s = self.series.setdefault(_key(labels), [[0] * len(self.buckets), 0.0, 0])
            for i, b in enumerate(self.buckets):
                if value <= b:
                    s[0][i] += 1
            s[1] += value
            s[2] += 1

    def render(self) -> list[str]:
        out = []
        with self._lock:
            for k, (counts, total, n) in sorted(self.series.items()):
                for b, c in zip(self.buckets, counts):
                    out.append(f"{self.name}_bucket{_fmt_labels(list(k) + [('le', _num(b))])} {c}")
                out.append(f"{self.name}_bucket{_fmt_labels(list(k) + [('le', '+Inf')])} {n}")
                out.append(f"{self.name}_sum{_fmt_labels(k)} {_num(total)}")
                out.append(f"{self.name}_count{_fmt_labels(k)} {n}")
        return out


def _get(cls, name, help, **kw):
    with _lock:
        m = _registry.get(name)
        if m is None:
            m = _registry[name] = cls(name, help, **kw)
        elif not isinstance(m, cls):
            raise ValueError(f"metric {name} already registered as {m.type}")
        return m


def counter(name: str, help: str = "") -> Counter:
    return _get(Counter, name, help)


def histogram(name: str, help: str = "", buckets=DEFAULT_BUCKETS) -> Histogram:
    return _get(Histogram, name, help, buckets=buckets)


def render_prometheus() -> str:
    """Prometheus text exposition format 0.0.4 (for a future /metrics route)."""
    lines: list[str] = []
    with _lock:
        metrics = sorted(_registry.values(), key=lambda m: m.name)
    for m in metrics:
        lines.append(f"# HELP {m.name} {m.help.replace(chr(92), chr(92) * 2).replace(chr(10), chr(92) + 'n')}")
        lines.append(f"# TYPE {m.name} {m.type}")
        lines.extend(m.render())
    return "\n".join(lines) + "\n"


def reset() -> None:
    with _lock:
        _registry.clear()
