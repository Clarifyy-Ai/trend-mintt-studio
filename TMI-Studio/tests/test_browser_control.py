import http.server
import logging
import threading
import time

import pytest

from tmi.tools import browser_control as bc

SECRET = "Hunter2-Sup3rSecret!"
OTP = "482913"

LOGIN_HTML = b"""<!doctype html><html><head><title>Fake Login</title></head><body>
<form id="login" onsubmit="event.preventDefault();document.getElementById('login').style.display='none';
 document.getElementById('otpf').style.display='block';window._pw=document.getElementById('pw').value;">
 <label for="user">Email</label><input id="user" name="email" type="email" placeholder="Email">
 <label for="pw">Password</label><input id="pw" name="password" type="password">
 <button type="submit">Log in</button></form>
<form id="otpf" style="display:none" onsubmit="event.preventDefault();
 document.body.innerHTML = (document.getElementById('otp').value==='482913' && window._pw==='Hunter2-Sup3rSecret!')
   ? '<h1>Welcome home</h1><a href=\\'/x\\'>Logout</a>' : '<h1>Bad</h1>';">
 <label for="otp">Verification code</label><input id="otp" name="otp" autocomplete="one-time-code">
 <button type="submit">Verify</button></form></body></html>"""


# ---- pure-python tests ------------------------------------------------------------
@pytest.mark.parametrize("url", ["file:///C:/Windows/win.ini", "chrome://settings", "javascript:alert(1)",
                                 "data:text/html,hi", "view-source:https://x.com", "ftp://x.com", ""])
def test_blocked_urls(url):
    with pytest.raises(bc.BrowserError):
        bc.check_url(url)


def test_allowed_urls():
    assert bc.check_url("https://instagram.com") == "https://instagram.com"
    assert bc.check_url("instagram.com/accounts/login") == "https://instagram.com/accounts/login"
    assert bc.check_url("http://127.0.0.1:8000/a", allow_loopback=True).startswith("http://127.0.0.1")


@pytest.mark.parametrize("url", ["http://127.0.0.1:8000/a", "http://localhost/a",
                                 "http://169.254.169.254/latest/meta-data/", "http://10.0.0.1/",
                                 "http://192.168.1.1/", "http://[::1]/", "http://host.local/"])
def test_private_browser_destinations_blocked_by_default(url):
    with pytest.raises(bc.BrowserError):
        bc.check_url(url)


def test_handoff_submit(caplog):
    q = bc.HandoffQueue()
    caplog.set_level(logging.DEBUG)
    req = q.create("password", "pw please", None, timeout=5)
    assert [p["request_id"] for p in q.pending()] == [req.id]
    assert q.pending()[0]["secret"] is True and "value" not in q.pending()[0]
    threading.Timer(0.1, lambda: q.submit(req.id, SECRET)).start()
    status, value = q.wait(req)
    assert status == "submitted" and value == SECRET
    assert q.pending() == [] and req.value is None
    assert not q.submit(req.id, "again")
    assert SECRET not in caplog.text


def test_handoff_timeout_and_cancel():
    q = bc.HandoffQueue()
    req = q.create("otp", "code", timeout=1)
    t = time.time()
    assert q.wait(req) == ("timeout", None) and time.time() - t < 3
    req2 = q.create("text", "x", timeout=5)
    threading.Timer(0.1, lambda: q.cancel(req2.id)).start()
    assert q.wait(req2)[0] == "cancelled"
    with pytest.raises(bc.BrowserError):
        q.create("bogus", "x")


def test_secret_field_metadata_detection():
    assert bc.BrowserSession._secret_meta({"type": "password"})
    assert bc.BrowserSession._secret_meta({"autocomplete": "one-time-code"})
    assert bc.BrowserSession._secret_meta({"name": "credit_card_number"})
    assert not bc.BrowserSession._secret_meta({"name": "search", "type": "text"})


def test_tool_registry_shape():
    names = {t["name"] for t in bc.TOOLS}
    assert {"browser_open", "browser_snapshot", "browser_screenshot", "browser_click", "browser_type",
            "browser_press", "browser_scroll", "browser_wait", "browser_back", "browser_tabs", "browser_close",
            "browser_request_user_input", "browser_login_assist"} <= names
    for t in bc.TOOLS:
        assert callable(t["handler"]) and t["parameters"]["type"] == "object"


def test_open_tool_blocks_file_url_without_browser():
    handler = next(t for t in bc.TOOLS if t["name"] == "browser_open")["handler"]
    out = handler({}, {"url": "file:///etc/passwd"})
    assert out["ok"] is False and "Blocked" in out["error"]


def test_queued_browser_action_is_cancelled_on_timeout():
    worker = bc._Worker()
    started, release = threading.Event(), threading.Event()
    executed = []

    def blocker():
        started.set()
        release.wait(2)

    thread = threading.Thread(target=lambda: worker.call(blocker, timeout=3), daemon=True)
    thread.start()
    try:
        assert started.wait(1)
        with pytest.raises(bc.BrowserError, match="cancelled before execution"):
            worker.call(lambda: executed.append(True), timeout=0.01)
    finally:
        release.set()
        thread.join(2)
        worker.stop()
    assert executed == []
    assert not worker.uncertain.is_set()


def test_running_browser_timeout_reports_unknown_outcome():
    worker = bc._Worker()
    started, release = threading.Event(), threading.Event()
    errors = []

    def action():
        started.set()
        release.wait(1)

    def invoke():
        try:
            worker.call(action, timeout=0.1)
        except bc.BrowserError as exc:
            errors.append(str(exc))

    thread = threading.Thread(target=invoke, daemon=True)
    try:
        thread.start()
        assert started.wait(1)
        thread.join(1)
        assert errors and "outcome unknown" in errors[0]
        assert worker.uncertain.is_set()
    finally:
        release.set()
        thread.join(1)
        worker.stop()


# ---- browser tests ------------------------------------------------------------------
def _chromium_ok():
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            b = p.chromium.launch(headless=True)
            b.close()
        return True
    except Exception:
        return False


needs_browser = pytest.mark.skipif(not _chromium_ok(), reason="playwright/chromium not installed")


@pytest.fixture(scope="module")
def server():
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(LOGIN_HTML)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/login"
    srv.shutdown()


@pytest.fixture()
def session(tmp_path):
    s = bc.BrowserSession(profile_dir=tmp_path / "profile", headless=True,
                          screenshot_dir=tmp_path / "shots", handoff=bc.HandoffQueue(),
                          allow_loopback=True)
    yield s
    s.shutdown()


def _answer(q, answers, stop):
    def loop():
        while not stop.is_set():
            for p in q.pending():
                q.submit(p["request_id"], answers[p["kind"]])
            time.sleep(0.05)
    threading.Thread(target=loop, daemon=True).start()


@needs_browser
def test_snapshot_masks_password_and_secret_not_returned(session, server):
    session.open(server)
    snap = session.snapshot()
    pw = next(e for e in snap["elements"] if e.get("type") == "password")
    stop = threading.Event()
    _answer(session.handoff, {"password": SECRET}, stop)
    res = session.request_user_input("password", "pw", field_ref=pw["ref"], timeout=10)
    stop.set()
    assert res["status"] == "submitted" and res["typed_into"] == pw["ref"]
    assert SECRET not in repr(res)
    snap2 = session.snapshot()
    assert SECRET not in repr(snap2)
    assert next(e for e in snap2["elements"] if e["ref"] == pw["ref"])["value"] == "********"
    shot = session.screenshot()
    assert shot["path"].endswith(".png")


@needs_browser
def test_direct_browser_type_refuses_password_and_blank_click_approval(session, server):
    session.open(server)
    snap = session.snapshot()
    pw = next(e for e in snap["elements"] if e.get("type") == "password")
    with pytest.raises(bc.BrowserError, match="direct user handoff"):
        session.type(pw["ref"], SECRET, secret=True)
    button = next(e for e in snap["elements"] if e.get("text") == "Log in")
    stop = threading.Event()
    _answer(session.handoff, {"confirm": ""}, stop)
    try:
        with pytest.raises(bc.BrowserError, match="did not approve"):
            session.click(button["ref"])
    finally:
        stop.set()


@needs_browser
def test_login_assist_full_flow(session, server, caplog):
    caplog.set_level(logging.DEBUG)
    stop = threading.Event()
    _answer(session.handoff, {"text": "me@example.com", "password": SECRET, "otp": OTP}, stop)
    res = bc.login_assist(session, server, timeout=15)
    stop.set()
    assert res["state"] == "logged_in", res
    assert res["steps"] == ["opened", "username:submitted", "password:submitted", "otp:submitted"]
    assert "Welcome home" in session.snapshot()["text"]
    for blob in (repr(res), caplog.text):
        assert SECRET not in blob and OTP not in blob


@needs_browser
def test_login_assist_cancel(session, server):
    def canceller():
        while True:
            for p in session.handoff.pending():
                session.handoff.cancel(p["request_id"])
                return
            time.sleep(0.05)
    threading.Thread(target=canceller, daemon=True).start()
    res = bc.login_assist(session, server, timeout=10)
    assert res["state"] == "cancelled"


@needs_browser
def test_bad_ref_error(session, server):
    session.open(server)
    with pytest.raises(bc.BrowserError):
        session.click("e99999")


def test_loopback_only_with_explicit_env_opt_in(monkeypatch):
    for env, expected in (("", False), ("1", True)):
        monkeypatch.setenv("TMI_BROWSER_ALLOW_LOOPBACK", env)
        bc.set_session(None)
        try:
            assert bc.get_session().allow_loopback is expected
        finally:
            bc.get_session()._worker.stop()
            bc._SESSION = None


def test_clean_close_clears_unknown_outcome(tmp_path):
    s = bc.BrowserSession(profile_dir=tmp_path, headless=True)
    try:
        s._worker.uncertain.set()
        s.close()  # nothing open: a clean close is a known state again
        assert not s._worker.uncertain.is_set()
    finally:
        s._worker.stop()
