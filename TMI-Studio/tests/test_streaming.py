"""Token streaming: provider parsers, gate metering, fallback, redaction, SSE endpoint."""

from web_auth import authorize
import json

import pytest

from tmi import auto_agent, providers
from tmi.errors import ProviderError
from tmi.http_client import HttpResponse
from tmi.streaming import StreamInterrupted, StreamRedactor, StreamResponse
from tmi.studio import Studio

KEY = "sk-fake-secret-key-123456"


def _sse(objs):
    return [("data: " + (o if isinstance(o, str) else json.dumps(o)) + "\n").encode() for o in objs]


def openai_lines(chunks, usage=True):
    objs = [{"choices": [{"delta": {"content": c}}]} for c in chunks]
    if usage:
        objs.append({"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 5}})
    return _sse(objs + ["[DONE]"])


def gemini_lines(chunks):
    return _sse([{"candidates": [{"content": {"parts": [{"text": c}]}}]} for c in chunks])


def ollama_lines(chunks):
    out = [json.dumps({"message": {"role": "assistant", "content": c}, "done": False}).encode() + b"\n" for c in chunks]
    out.append(json.dumps({"message": {"content": ""}, "done": True, "eval_count": 3}).encode() + b"\n")
    return out


def broken(lines, after):
    def gen():
        for i, line in enumerate(lines):
            if i == after:
                raise ConnectionResetError("socket closed")
            yield line
    return gen()


class StreamFake:
    """Scripted stream transport: each entry is a StreamResponse or a callable(url)->StreamResponse."""

    def __init__(self, replies):
        self.replies, self.urls, self.bodies = list(replies), [], []

    def __call__(self, method, url, headers, body, timeout):
        self.urls.append(url)
        self.bodies.append(json.loads(body))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def no_plain(*a, **k):
    raise AssertionError("non-stream transport must not be used")


@pytest.fixture
def studio_for(tmp_path):
    made = []

    def _make(stream, extra=None):
        env = {"TMI_PROVIDER_MODE": "live", "OPENAI_API_KEY": KEY, "GEMINI_API_KEY": "AIzaFAKEgeminikey1234",
               "TMI_OLLAMA_FALLBACK": "0", **(extra or {})}
        studio = Studio.open(project=tmp_path, data_path=tmp_path / f"data{len(made)}", use_process_env=False,
                             environ=env, transport=no_plain, stream_transport=stream)
        made.append(studio)
        return studio

    yield _make
    for s in made:
        s.close()


def _grant(studio, provider, amount=0.5):
    row = studio.gate.request_spend(provider=provider, operation="chat", amount_usd=amount)
    studio.gate.grant(row["id"])
    return row["id"]


# ---- provider clients ---------------------------------------------------------------

def test_openai_stream_tokens_in_order_and_ledger(studio_for):
    fake = StreamFake([StreamResponse(200, {}, openai_lines(["Hel", "lo ", "world"]))])
    studio = studio_for(fake)
    got = []
    result = providers.openai_chat_stream(studio.settings, studio.gate, fake, messages=[{"role": "user", "content": "hi"}],
                                          model="gpt-test", approval_id=_grant(studio, "openai"), on_token=got.append)
    assert got == ["Hel", "lo ", "world"] and result["text"] == "".join(got)
    assert fake.bodies[0]["stream"] is True
    rows = [r for r in studio.db.ledger() if r["provider"] == "openai"]
    assert len(rows) == 1 and rows[0]["actual_usd"] is not None


def test_gemini_stream_tokens_and_ledger(studio_for):
    fake = StreamFake([StreamResponse(200, {}, gemini_lines(["A", "B", "C"]))])
    studio = studio_for(fake)
    got = []
    result = providers.gemini_text_stream(studio.settings, studio.gate, fake, prompt="x", model="gemini-test",
                                          approval_id=_grant(studio, "gemini"), on_token=got.append)
    assert got == ["A", "B", "C"] and result["text"] == "ABC"
    assert "streamGenerateContent?alt=sse" in fake.urls[0]
    assert any(r["provider"] == "gemini" for r in studio.db.ledger())


def test_ollama_stream_tokens_and_free_ledger(studio_for):
    fake = StreamFake([StreamResponse(200, {}, ollama_lines(["x", "y", "z"]))])
    studio = studio_for(fake)
    got = []
    result = providers.ollama_chat_stream(studio.settings, fake, messages=[{"role": "user", "content": "q"}],
                                          on_token=got.append, gate=studio.gate)
    assert got == ["x", "y", "z"] and result["text"] == "xyz" and result["actual_usd"] == 0.0
    assert fake.bodies[0]["stream"] is True and fake.urls[0].endswith("/api/chat")
    rows = [r for r in studio.db.ledger() if r["provider"] == "ollama"]
    assert len(rows) == 1 and rows[0]["actual_usd"] == 0.0


def test_fallback_to_ollama_before_first_token(studio_for):
    fake = StreamFake([StreamResponse(503, {}, [], b"overloaded"), StreamResponse(200, {}, ollama_lines(["lo", "cal"]))])
    studio = studio_for(fake, {"TMI_OLLAMA_FALLBACK": "1"})
    got = []
    result = providers.llm_text_stream(studio.settings, studio.gate, fake, provider="openai", prompt="q",
                                       approval_id=_grant(studio, "openai"), on_token=got.append)
    assert result["provider"] == "ollama" and result["text"] == "local" and got == ["lo", "cal"]
    assert "server error 503" in result["fallback_notice"]


def test_error_mid_stream_keeps_partial_and_no_fallback(studio_for):
    fake = StreamFake([StreamResponse(200, {}, broken(openai_lines(["one ", "two ", "three"]), 2))])
    studio = studio_for(fake, {"TMI_OLLAMA_FALLBACK": "1"})
    got = []
    with pytest.raises(StreamInterrupted) as info:
        providers.llm_text_stream(studio.settings, studio.gate, fake, provider="openai", prompt="q",
                                  approval_id=_grant(studio, "openai"), on_token=got.append)
    assert info.value.partial == "one two " and got == ["one ", "two "]
    assert len(fake.urls) == 1  # no fallback call after tokens were shown
    assert any(r["provider"] == "openai" and r["actual_usd"] is None for r in studio.db.ledger())


def test_http_error_raises_provider_error(studio_for):
    fake = StreamFake([StreamResponse(400, {}, [], b"bad request")])
    studio = studio_for(fake)
    with pytest.raises(ProviderError):
        providers.ollama_chat_stream(studio.settings, fake, messages=[], on_token=lambda c: None)


def test_openai_tool_call_deltas_accumulate(studio_for):
    lines = _sse([
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "web_", "arguments": "{\"q"}}]}}]},
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"name": "search", "arguments": "\": 1}"}}]}}]},
        "[DONE]"])
    from tmi.streaming import openai_stream
    out = openai_stream(None, StreamResponse(200, {}, lines), lambda c: None)
    assert out["calls"] == [{"id": "c1", "name": "web_search", "arguments": {"q": 1}}]


# ---- redaction ----------------------------------------------------------------------

def test_redactor_handles_secret_split_across_chunks():
    secret = "mysupersecretvalue42"
    r = StreamRedactor([secret], holdback=8)
    pieces = ["The key is mysuper", "secretval", "ue42 and more text " * 3]
    out = "".join(r.feed(p) for p in pieces) + r.flush()
    assert secret not in out and "mysuper" not in out
    assert out.startswith("The key is ****") and out.endswith("more text ")


def test_auto_run_never_streams_secret(studio_for):
    fake = StreamFake([StreamResponse(200, {}, openai_lines(["your key: sk-fake-sec", "ret-key-123456 ok"]))])
    studio = studio_for(fake)
    agent = studio.db.get_agent(studio.active_agent()["id"])
    conv = studio.db.active_conversation_id(agent["id"])
    run = auto_agent.start_run(studio, agent, conv, "hi", _grant(studio, agent["provider"]))
    v = auto_agent.advance(studio, run["id"])
    streamed = "".join(t["text"] for t in run["tokens"])
    assert v["status"] == "done" and KEY not in streamed and "sk-fake-sec" not in streamed
    assert KEY not in v["final"] and streamed.endswith("ok")


# ---- auto agent + SSE endpoint ------------------------------------------------------

def test_auto_run_streams_final_answer(studio_for):
    fake = StreamFake([StreamResponse(200, {}, openai_lines(["Hi ", "there", "!"]))])
    studio = studio_for(fake)
    agent = studio.db.get_agent(studio.active_agent()["id"])
    conv = studio.db.active_conversation_id(agent["id"])
    chat = _grant(studio, agent["provider"])
    run = auto_agent.start_run(studio, agent, conv, "hello", chat)
    v = auto_agent.advance(studio, run["id"])
    assert v["status"] == "done" and v["final"] == "Hi there!"
    assert "".join(t["text"] for t in run["tokens"]) == "Hi there!"
    assert studio.db.get_approval(chat)["status"] == "consumed"
    assert any(r["provider"] == "openai" for r in studio.db.ledger())


def test_auto_run_mid_stream_error_keeps_partial(studio_for):
    fake = StreamFake([StreamResponse(200, {}, broken(openai_lines(["Part", "ial", "x"]), 2))])
    studio = studio_for(fake, {"TMI_OLLAMA_FALLBACK": "1"})
    agent = studio.db.get_agent(studio.active_agent()["id"])
    conv = studio.db.active_conversation_id(agent["id"])
    run = auto_agent.start_run(studio, agent, conv, "hello", _grant(studio, agent["provider"]))
    v = auto_agent.advance(studio, run["id"])
    assert v["status"] == "error" and v["final"] == "Partial" and "interrupted" in v["error"]
    assert len(fake.urls) == 1


def test_auto_run_cancel_while_streaming(studio_for):
    holder = {}

    def lines():
        yield from openai_lines(["a", "b"], usage=False)[:1]
        holder["run"]["cancel"] = True
        yield from openai_lines(["c", "d"])

    fake = StreamFake([StreamResponse(200, {}, lines())])
    studio = studio_for(fake)
    agent = studio.db.get_agent(studio.active_agent()["id"])
    conv = studio.db.active_conversation_id(agent["id"])
    run = auto_agent.start_run(studio, agent, conv, "hello", _grant(studio, agent["provider"]))
    holder["run"] = run
    v = auto_agent.advance(studio, run["id"])
    assert v["status"] == "cancelled" and v["final"] == "a"


def test_sse_endpoint_event_sequence(studio_for):
    from fastapi.testclient import TestClient

    from tmi.web.server import create_app

    fake = StreamFake([
        StreamResponse(200, {}, _sse([{"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "function": {
            "name": "capabilities", "arguments": "{}"}}]}}]}, "[DONE]"])),
        StreamResponse(200, {}, openai_lines(["Fin", "al"])),
    ])
    studio = studio_for(fake)
    agent = studio.db.get_agent(studio.active_agent()["id"])
    conv = studio.db.active_conversation_id(agent["id"])
    run = auto_agent.start_run(studio, agent, conv, "what can you do", _grant(studio, agent["provider"]))
    auto_agent.advance(studio, run["id"])
    with TestClient(create_app(studio)) as c:
        authorize(c)
        with c.stream("GET", f"/api/auto/runs/{run['id']}/stream") as resp:
            assert resp.headers["content-type"].startswith("text/event-stream")
            body = "".join(resp.iter_text())
        assert c.get(f"/api/auto/runs/{run['id']}").json()["status"] == "done"  # polling still works
        assert c.get("/api/auto/runs/nope/stream").status_code == 404
    events = [(blk.split("\n")[0][7:], json.loads(blk.split("\n")[1][6:]))
              for blk in body.strip().split("\n\n") if blk.startswith("event:")]
    names = [n for n, _ in events]
    assert names[-2:] == ["final", "done"] and "approval" not in names and "error" not in names
    tokens = "".join(d["text"] for n, d in events if n == "token")
    assert tokens == "Final" and events[-2][1]["final"] == "Final"
    assert names.index("token") < names.index("final")
    assert events[names.index("step")][1]["name"] == "capabilities"
