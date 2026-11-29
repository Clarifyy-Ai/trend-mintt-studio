"""Spans for runs, model calls and tool calls.

Finished spans are kept in an in-memory ring (per run_id) for the UI run
inspector. If OTEL_EXPORTER_OTLP_ENDPOINT (or ..._TRACES_ENDPOINT) is set and
the OpenTelemetry SDK plus OTLP exporter are importable, spans are also
exported via OTLP.
"""

from __future__ import annotations

import contextvars
import functools
import itertools
import os
import threading
import time
import uuid
from collections import OrderedDict, deque
from contextlib import contextmanager
from typing import Any, Iterator

from .logging import scrub

MAX_RUNS = 200
MAX_SPANS_PER_RUN = 2000

_current: contextvars.ContextVar["Span | None"] = contextvars.ContextVar("tmi_span", default=None)
_lock = threading.Lock()
_runs: "OrderedDict[str, deque]" = OrderedDict()
_otel_tracer: Any = None
_otel_checked = False
_seq = itertools.count()


def _otel() -> Any:
    global _otel_tracer, _otel_checked
    if _otel_checked:
        return _otel_tracer
    _otel_checked = True
    if not (os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT")
            or os.environ.get("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT")):
        return None
    try:
        from opentelemetry import trace
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        provider = TracerProvider()
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
        trace.set_tracer_provider(provider)
        _otel_tracer = trace.get_tracer("tmi")
    except Exception:
        _otel_tracer = None
    return _otel_tracer


class Span:
    __slots__ = ("name", "kind", "run_id", "span_id", "parent_id", "start", "end",
                 "attributes", "status", "error", "seq")

    def __init__(self, name: str, kind: str, run_id: str, parent_id: str | None,
                 attributes: dict[str, Any]):
        self.name, self.kind, self.run_id, self.parent_id = name, kind, run_id, parent_id
        self.span_id = uuid.uuid4().hex[:16]
        self.start, self.end = time.time(), None
        self.attributes = dict(attributes)
        self.status, self.error = "ok", None
        self.seq = next(_seq)

    def set(self, **attrs: Any) -> "Span":
        """Set attributes, e.g. tokens_in, tokens_out, cost_usd, model, tool, status."""
        self.attributes.update(attrs)
        return self

    def to_dict(self) -> dict[str, Any]:
        dur = None if self.end is None else round((self.end - self.start) * 1000, 3)
        return scrub({"name": self.name, "kind": self.kind, "run_id": self.run_id,
                      "span_id": self.span_id, "parent_id": self.parent_id,
                      "start": self.start, "end": self.end, "duration_ms": dur,
                      "seq": self.seq, "status": self.status, "error": self.error,
                      "attributes": self.attributes})


def _record(sp: Span) -> None:
    with _lock:
        ring = _runs.get(sp.run_id)
        if ring is None:
            ring = _runs[sp.run_id] = deque(maxlen=MAX_SPANS_PER_RUN)
            while len(_runs) > MAX_RUNS:
                _runs.popitem(last=False)
        else:
            _runs.move_to_end(sp.run_id)
        ring.append(sp.to_dict())


@contextmanager
def span(name: str, kind: str = "internal", run_id: str | None = None,
         **attributes: Any) -> Iterator[Span]:
    """Open a span. kind: run | model | tool | internal.

    Children inherit run_id from the enclosing span. A ``status`` attribute,
    if set, overrides the computed ok/error status.
    """
    parent = _current.get()
    rid = run_id or (parent.run_id if parent else uuid.uuid4().hex[:12])
    sp = Span(name, kind, rid, parent.span_id if parent else None, attributes)
    token = _current.set(sp)
    tracer = _otel()
    ocm = tracer.start_as_current_span(name) if tracer else None
    osp = ocm.__enter__() if ocm else None
    try:
        yield sp
    except BaseException as exc:
        sp.status, sp.error = "error", f"{type(exc).__name__}: {exc}"
        raise
    finally:
        sp.end = time.time()
        if "status" in sp.attributes:
            sp.status = str(sp.attributes.pop("status"))
        _current.reset(token)
        _record(sp)
        if osp is not None:
            try:
                d = sp.to_dict()
                for k, v in d["attributes"].items():
                    if isinstance(v, (str, bool, int, float)):
                        osp.set_attribute(f"tmi.{k}", v)
                osp.set_attribute("tmi.run_id", rid)
                osp.set_attribute("tmi.kind", kind)
                osp.set_attribute("tmi.status", sp.status)
            finally:
                ocm.__exit__(None, None, None)


def traced(name: str | None = None, kind: str = "internal", **attributes: Any):
    """Decorator form of span()."""
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*a, **kw):
            with span(name or fn.__qualname__, kind, **attributes):
                return fn(*a, **kw)
        return wrapper
    return deco


def current_span() -> Span | None:
    return _current.get()


def get_trace(run_id: str) -> list[dict[str, Any]]:
    """Finished spans for a run, ordered by start time."""
    with _lock:
        spans = list(_runs.get(run_id, ()))
    return sorted(spans, key=lambda s: (s["start"], s["seq"]))


def list_runs() -> list[str]:
    with _lock:
        return list(_runs.keys())


def reset() -> None:
    with _lock:
        _runs.clear()
