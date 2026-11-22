"""Browser task agent: scripted fake LLM driving a headless browser against a local fake site."""

import http.server
import json
import re
import threading
import time

import pytest

from tmi.http_client import HttpResponse
from tmi.studio import Studio
from tmi.tools import browser_agent as ba
from tmi.tools import browser_control as bc

SECRET = "Hunter2-Sup3rSecret!"
API_KEY = "sk-test-FAKEKEY1234567890abcdef"

PAGES = {
    "/": b"""<!doctype html><html><head><title>Fake Home</title></head><body>
<h1>Fake Tube</h1><a href="/videos">Videos</a> <a href="/login">Sign in</a> <a href="/compose">Compose</a></body></html>""",
    "/videos": b"""<!doctype html><html><head><title>Videos</title></head><body>
<h1>Top videos</h1><ol><li>Telugu Doc One</li><li>Telugu Doc Two</li><li>Telugu Doc Three</li></ol></body></html>""",
    "/login": b"""<!doctype html><html><head><title>Login</title></head><body>
<label for="user">Email</label><input id="user" name="email" type="email">
<label for="pw">Password</label><input id="pw" name="password" type="password">
<button onclick="document.title='Logged '+(document.getElementById('pw').value.length)">Log in</button></body></html>""",
    "/compose": b"""<!doctype html><html><head><title>Compose</title></head><body>
<textarea id="msg" aria-label="Message"></textarea>
<button id="post" onclick="document.title='POSTED'">Post</button></body></html>""",
}


def _chromium_ok():
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            p.chromium.launch(headless=True).close()
        return True
    except Exception:
        return False


needs_browser = pytest.mark.skipif(not _chromium_ok(), reason="playwright/chromium not installed")


@pytest.fixture(scope="module")
def site():
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = PAGES.get(self.path.split("?")[0], b"<html><title>404</title></html>")
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture()
def studio(tmp_path, monkeypatch):
    monkeypatch.setenv("TMI_BROWSER_HEADLESS", "1")
    s = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False,
                    environ={"TMI_PROVIDER_MODE": "live", "OPENAI_API_KEY": API_KEY})
    yield s
    s.close()


@pytest.fixture()
def session(studio):
    s = bc.BrowserSession(profile_dir=studio.settings.data_dir / "profile", headless=True,
                          screenshot_dir=studio.settings.data_dir / "media" / "screenshots", handoff=bc.HandoffQueue(),
                          allow_loopback=True)
    yield s
    s.shutdown()


def ref_for(user_text: str, label: str) -> str:
    for line in user_text.splitlines():
        m = re.match(r"(e\d+) ", line)
        if m and label.lower() in line.lower():
            return m.group(1)
    raise AssertionError(f"no element {label!r} in snapshot:\n{user_text}")


class FakeLLM:
    """Scripted OpenAI transport. Each script item: fn(user_text) -> (name, args)."""

    def __init__(self, script):
        self.script = list(script)
        self.bodies: list[str] = []

    def __call__(self, method, url, headers, body, timeout):
        text = body.decode()
        self.bodies.append(text)
        user = json.loads(text)["messages"][1]["content"]
        name, args = self.script.pop(0)(user) if self.script else ("browser_wait", {"seconds": 0.1})
        msg = {"role": "assistant", "content": None, "tool_calls": [
            {"id": f"c{len(self.bodies)}", "type": "function",
             "function": {"name": name, "arguments": json.dumps(args)}}]}
        return HttpResponse(200, {}, json.dumps({"choices": [{"message": msg}],
                                                 "usage": {"prompt_tokens": 100, "completion_tokens": 10}}).encode())


def approve(studio, amount):
    row = studio.gate.request_spend(provider="openai", operation="browser_task", amount_usd=amount)
    studio.gate.grant(row["id"])
    return row["id"]


def answer(handoff, decide, stop):
    def loop():
        while not stop.is_set():
            for p in handoff.pending():
                v = decide(p)
                if v is None:
                    handoff.cancel(p["request_id"])
                else:
                    handoff.submit(p["request_id"], v)
            time.sleep(0.05)
    threading.Thread(target=loop, daemon=True).start()


def run(studio, session, llm, steps=10, **kw):
    agent = studio.active_agent() | {"provider": "openai", "model": "gpt-test"}
    cap = ba.step_estimate_usd(studio, agent) * steps
    return ba.run_task(studio, kw.pop("goal", "test goal"), approve(studio, cap), max_steps=steps, agent=agent,
                       transport=llm, session=session, confirm_timeout=5, **kw)


# ---- pure tests ----------------------------------------------------------------------
def test_tools_entry_shape_and_classifiers():
    spec = ba.TOOLS[0]
    assert spec["name"] == "browser_run_task" and callable(spec["handler"])
    assert spec["parameters"]["type"] == "object"
    assert ba.is_secret_field({"type": "password"})
    assert ba.is_secret_field({"type": "text", "autocomplete": "one-time-code"})
    assert ba.is_secret_field({"name": "cardnumber"})
    assert not ba.is_secret_field({"type": "search", "name": "q"})
    assert ba.is_irreversible({"text": "Post"}) and ba.is_irreversible({"text": "Place order"})
    assert not ba.is_irreversible({"text": "Videos"})


def test_browser_confirmation_requires_explicit_yes():
    for value in ("", None, "maybe", "no", "deny", "0"):
        assert not ba.is_affirmative(value)
    for value in ("yes", "Y", "approve", "true"):
        assert ba.is_affirmative(value)


def test_no_llm_request_without_granted_approval(studio):
    llm = FakeLLM([])
    pending = studio.gate.request_spend(provider="openai", operation="browser_task", amount_usd=1.0)
    for appr in ("", pending["id"]):
        with pytest.raises(Exception):
            ba.run_task(studio, "x", appr, transport=llm, session=object())
    assert llm.bodies == []


# ---- browser tests -------------------------------------------------------------------
@needs_browser
def test_multistep_navigate_click_extract(studio, session, site):
    llm = FakeLLM([
        lambda u: ("browser_open", {"url": site + "/"}),
        lambda u: ("browser_click", {"ref": ref_for(u, "link 'Videos")}),
        lambda u: ("finish", {"summary": "Listed the top videos.",
                              "result": "\n".join(re.findall(r"Telugu Doc \w+", u))}),
    ])
    progress = []
    out = run(studio, session, llm, goal="list top videos", progress=lambda d, t, m: progress.append(m))
    assert out["stopped"] == "finished" and out["calls"] == 3
    assert "Telugu Doc One" in out["result"] and "Telugu Doc Three" in out["result"]
    assert [s["step"] for s in out["steps"]] == [1, 2, 3] and progress
    assert out["media"] and out["media"][0].startswith("media/screenshots/")
    ledger = studio.db._conn.execute("SELECT COUNT(*) FROM ledger WHERE mock = 0").fetchone()[0]
    assert ledger == 3


@needs_browser
def test_password_typing_refused_and_handoff_used(studio, session, site):
    llm = FakeLLM([
        lambda u: ("browser_open", {"url": site + "/login"}),
        lambda u: ("browser_type", {"ref": ref_for(u, "type=password"), "text": "guessed-pw"}),
        lambda u: ("browser_request_user_input", {"kind": "password", "prompt": "pw",
                                                  "field_ref": ref_for(u, "type=password")}),
        lambda u: ("browser_click", {"ref": ref_for(u, "button 'Log in")}),
        lambda u: ("finish", {"summary": "logged in", "result": re.search(r"Title: (.*)", u).group(1)}),
    ])
    stop = threading.Event()
    answer(session.handoff, lambda p: SECRET if p["kind"] == "password" else "yes", stop)
    try:
        out = run(studio, session, llm)
    finally:
        stop.set()
    assert "Refused" in out["steps"][1]["result"]
    assert out["result"] == f"Logged {len(SECRET)}"  # secret typed by the handoff, not the model
    blob = "\n".join(llm.bodies) + json.dumps(out)
    assert SECRET not in blob


@needs_browser
def test_irreversible_click_requires_confirm_and_deny_blocks(studio, session, site):
    llm = FakeLLM([
        lambda u: ("browser_open", {"url": site + "/compose"}),
        lambda u: ("browser_click", {"ref": ref_for(u, "button 'Post")}),
        lambda u: ("finish", {"summary": "declined", "result": re.search(r"Title: (.*)", u).group(1)}),
    ])
    seen = []
    stop = threading.Event()
    answer(session.handoff, lambda p: (seen.append(p), None)[1], stop)  # user cancels/denies
    try:
        out = run(studio, session, llm)
    finally:
        stop.set()
    assert seen and seen[0]["kind"] == "confirm" and "Post" in seen[0]["prompt"]
    assert "NOT performed" in out["steps"][1]["result"]
    assert out["result"] == "Compose"  # never became POSTED


@needs_browser
def test_blank_confirmation_does_not_post(studio, session, site):
    llm = FakeLLM([
        lambda u: ("browser_open", {"url": site + "/compose"}),
        lambda u: ("browser_click", {"ref": ref_for(u, "button 'Post")}),
        lambda u: ("finish", {"summary": "not posted", "result": re.search(r"Title: (.*)", u).group(1)}),
    ])
    stop = threading.Event()
    answer(session.handoff, lambda _p: "", stop)
    try:
        out = run(studio, session, llm)
    finally:
        stop.set()
    assert out["result"] == "Compose"
    assert "NOT performed" in out["steps"][1]["result"]


@needs_browser
def test_max_steps_and_cost_cap_stop(studio, session, site):
    llm = FakeLLM([lambda u: ("browser_open", {"url": site + "/"})])
    out = run(studio, session, llm, steps=3)
    assert out["stopped"] == "max_steps" and out["calls"] == 3
    # cap only covers 2 steps although max_steps is 5
    agent = studio.active_agent() | {"provider": "openai", "model": "gpt-test"}
    est = ba.step_estimate_usd(studio, agent)
    llm2 = FakeLLM([])
    out2 = ba.run_task(studio, "g", approve(studio, est * 2), max_steps=5, agent=agent, transport=llm2,
                       session=session)
    assert out2["stopped"] == "cost_cap" and len(llm2.bodies) == 2


@needs_browser
def test_cancel_stops(studio, session, site):
    ev = threading.Event()

    def step(u):
        ev.set()
        return ("browser_open", {"url": site + "/"})
    llm = FakeLLM([step] * 10)
    out = run(studio, session, llm, steps=10, cancel_event=ev)
    assert out["stopped"] == "cancelled" and len(llm.bodies) == 1


@needs_browser
def test_secrets_never_in_llm_bodies(studio, session, site):
    llm = FakeLLM([
        lambda u: ("browser_open", {"url": site + "/videos"}),
        lambda u: ("finish", {"summary": "done"}),
    ])
    out = run(studio, session, llm, goal=f"look at videos, my key is {API_KEY}")
    assert out["stopped"] == "finished"
    assert all(API_KEY not in b for b in llm.bodies)
