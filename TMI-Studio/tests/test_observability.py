import json
import logging
import logging.handlers
import re

import pytest

from tmi.observability import audit as audit_mod
from tmi.observability import logging as olog
from tmi.observability import metrics, tracing

SECRET = "hunter2-very-private-value-XYZ"


@pytest.fixture(autouse=True)
def _clean():
    olog.clear_secret_providers()
    tracing.reset()
    metrics.reset()
    audit_mod.set_audit_repository(None)
    yield
    olog.shutdown()
    olog.clear_secret_providers()
    audit_mod.set_audit_repository(None)


def _read_logs(d):
    return "".join(p.read_text(encoding="utf-8") for p in (d / "logs").glob("tmi.jsonl*"))


def test_logs_are_json_and_redacted(tmp_path):
    olog.register_secret_provider(lambda: [SECRET])
    olog.configure(tmp_path)
    log = logging.getLogger("tmi.test")
    log.info("using key %s and sk-abcdefghijklmnop", SECRET, extra={"token_hint": SECRET})
    olog.get_logger("sl").info("structured", api=SECRET, nested={"k": [SECRET]})
    olog.shutdown()
    text = _read_logs(tmp_path)
    assert SECRET not in text
    assert "sk-abcdefghijklmnop" not in text
    lines = [json.loads(l) for l in text.splitlines()]
    assert any(l["event"].startswith("using key") for l in lines)
    assert all("level" in l and "ts" in l for l in lines)


def test_configure_idempotent(tmp_path):
    olog.configure(tmp_path)
    olog.configure(tmp_path)
    handlers = [h for h in logging.getLogger("tmi").handlers
                if isinstance(h, logging.handlers.RotatingFileHandler)]
    assert len(handlers) == 1


def test_rotation(tmp_path):
    olog.configure(tmp_path, max_bytes=500, backup_count=2)
    log = logging.getLogger("tmi.rot")
    for i in range(100):
        log.info("line %d %s", i, "x" * 50)
    olog.shutdown()
    files = sorted(p.name for p in (tmp_path / "logs").glob("tmi.jsonl*"))
    assert "tmi.jsonl.1" in files and len(files) <= 3


def test_span_nesting_and_get_trace():
    with tracing.span("run", kind="run", run_id="r1") as run:
        with tracing.span("gpt", kind="model") as m:
            m.set(tokens_in=10, tokens_out=5, cost_usd=0.002)
        with pytest.raises(RuntimeError):
            with tracing.span("search", kind="tool"):
                raise RuntimeError("boom")
    spans = tracing.get_trace("r1")
    assert [s["name"] for s in spans] == ["run", "gpt", "search"]
    by = {s["name"]: s for s in spans}
    assert by["gpt"]["parent_id"] == run.span_id
    assert by["search"]["parent_id"] == run.span_id and by["search"]["status"] == "error"
    assert by["run"]["parent_id"] is None
    assert by["gpt"]["attributes"]["tokens_in"] == 10
    assert by["gpt"]["attributes"]["cost_usd"] == 0.002
    assert tracing.get_trace("missing") == []


def test_traced_decorator_and_redacted_attrs():
    olog.register_secret_provider(lambda: [SECRET])

    @tracing.traced("tool.x", kind="tool")
    def f():
        tracing.current_span().set(arg=SECRET, status="denied")
        return 1

    with tracing.span("run", kind="run", run_id="r2"):
        assert f() == 1
    s = [x for x in tracing.get_trace("r2") if x["name"] == "tool.x"][0]
    assert s["status"] == "denied"
    assert SECRET not in json.dumps(s)


def test_prometheus_format():
    c = metrics.counter("tmi_tool_calls_total", "Tool calls")
    c.inc(tool="search")
    c.inc(2, tool="search")
    h = metrics.histogram("tmi_model_latency_seconds", "Latency", buckets=(0.1, 1))
    h.observe(0.05, model="a")
    h.observe(0.5, model="a")
    text = metrics.render_prometheus()
    assert "# TYPE tmi_tool_calls_total counter" in text
    assert 'tmi_tool_calls_total{tool="search"} 3' in text
    assert "# TYPE tmi_model_latency_seconds histogram" in text
    assert 'tmi_model_latency_seconds_bucket{model="a",le="0.1"} 1' in text
    assert 'tmi_model_latency_seconds_bucket{model="a",le="1"} 2' in text
    assert 'tmi_model_latency_seconds_bucket{model="a",le="+Inf"} 2' in text
    assert 'tmi_model_latency_seconds_count{model="a"} 2' in text
    line_re = re.compile(r'^(# (HELP|TYPE) .+|[a-zA-Z_:][\w:]*(\{.*\})? \S+)$')
    assert all(line_re.match(l) for l in text.strip().splitlines())
    with pytest.raises(ValueError):
        c.inc(-1)


def test_audit_never_contains_secret(tmp_path):
    olog.register_secret_provider(lambda: [SECRET])
    repo = audit_mod.configure(tmp_path)
    audit_mod.audit("vault_read", "read", actor="u1", target="openai",
                    details={"value": "other-secret-abc", "note": f"got {SECRET}"})
    audit_mod.audit("settings_change", "update", details={"api_key": "x", "field": "theme"},
                    extra_secrets=["extra-secret-999"], target="extra-secret-999")
    audit_mod.audit("approval", "approve", details={"items": [SECRET]})
    raw = repo.path.read_text(encoding="utf-8")
    for s in (SECRET, "other-secret-abc", "extra-secret-999", SECRET[-4:]):
        assert s not in raw
    events = repo.query()
    assert len(events) == 3 and events[0]["details"]["value"] == audit_mod.WITHHELD
    assert repo.query(kind="approval")[0]["action"] == "approve"
    with pytest.raises(ValueError):
        audit_mod.audit("bogus", "x")


def test_audit_append_only(tmp_path):
    repo = audit_mod.configure(tmp_path)
    audit_mod.audit("outbound_send", "email")
    first = repo.path.read_text(encoding="utf-8")
    audit_mod.audit("machine_control", "click")
    assert repo.path.read_text(encoding="utf-8").startswith(first)
