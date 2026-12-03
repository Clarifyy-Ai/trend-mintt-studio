"""TM Browser: a persistent, headed Chromium the chat agent can drive.

Playwright's sync API is thread-affine, so every browser call runs on one
dedicated worker thread (``_Worker``). Callers (FastAPI handlers, the chat
agent) submit closures and wait with a timeout.

User-input handoff: when a page needs a password, OTP, CAPTCHA or a
confirmation, a tool calls ``request_user_input``. That registers a pending
request (visible to the web UI via ``get_pending_requests``), blocks the
*calling* thread (never the browser worker) until the UI calls
``submit_user_input`` / ``cancel_user_input`` or the timeout passes, and, if a
field ref was given, types the value straight into the page. Secret values are
never returned to the LLM, logged, written to disk, or shown in snapshots.
"""

from __future__ import annotations

import logging
import ipaddress
import os
import queue
import re
import threading
import time
import uuid
from concurrent.futures import Future
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from tmi.redact import redact

log = logging.getLogger(__name__)


def _missing_browser(exc: BaseException) -> bool:
    text = str(exc).lower()
    return ("executable doesn't exist" in text or "browser is not installed" in text
            or "please run the following command" in text or "playwright install" in text)

# ---- limits --------------------------------------------------------------------
ACTION_TIMEOUT_MS = 15_000
NAV_TIMEOUT_MS = 30_000
CALL_TIMEOUT_S = 60.0
MAX_TEXT_CHARS = 6_000
MAX_ELEMENTS = 150
MAX_FIELD_CHARS = 120
MAX_TYPE_CHARS = 5_000
MAX_WAIT_S = 30.0
DEFAULT_INPUT_TIMEOUT_S = 300.0
MAX_INPUT_TIMEOUT_S = 900.0
INPUT_KINDS = ("password", "otp", "text", "captcha", "confirm")
SECRET_KINDS = ("password", "otp")
BLOCKED_SCHEMES = ("file", "chrome", "chrome-extension", "devtools", "javascript", "data", "view-source", "about", "edge")
ALLOWED_SCHEMES = ("http", "https")
_SECRET_FIELD = re.compile(r"pass(word|code)?|pwd|\bpin\b|otp|2fa|mfa|totp|one.?time|verification|"
                           r"security.?code|auth.?code|card|\bcc\b|cvv|cvc|expir|iban|routing|"
                           r"account.?number|ssn|social.?security", re.I)
_SECRET_AUTOCOMPLETE = {"current-password", "new-password", "one-time-code", "cc-number", "cc-csc",
                        "cc-exp", "cc-exp-month", "cc-exp-year"}
_IRREVERSIBLE = re.compile(r"\b(post|send|submit|buy|pay|purchase|checkout|place order|confirm order|"
                           r"delete|remove|publish|follow|unfollow|subscribe|share|tweet|reply|transfer|"
                           r"donate|book now|unsubscribe)\b", re.I)
_COMPOSER = re.compile(r"message|comment|reply|caption|tweet|post|chat|write|compose|what'?s on your mind", re.I)
_AFFIRMATIVE = {"yes", "y", "allow", "approve", "confirmed", "true", "1"}


class BrowserError(RuntimeError):
    pass


def _clip(text: Any, limit: int = MAX_FIELD_CHARS) -> str:
    s = "" if text is None else re.sub(r"\s+", " ", str(text)).strip()
    return s if len(s) <= limit else s[: limit - 1] + "…"


# ---- URL safety ------------------------------------------------------------------
def check_profile_location(profile_dir: Path) -> None:
    """Refuse a persistent profile (cookies, saved logins) inside a cloud-synced folder."""
    from tmi.paths import is_synced_path, user_data_dir
    if is_synced_path(profile_dir):
        raise BrowserError(
            f"Refusing to open the TM Browser profile at {profile_dir}: it is inside a cloud-synced "
            "folder (OneDrive/Dropbox/Google Drive/iCloud), which would upload your cookies and saved "
            f"logins. Fix: unset TMI_DATA_DIR (default is {user_data_dir()}) or point TMI_DATA_DIR at a "
            "local, non-synced folder, then run 'tmi data migrate' to copy existing data.")


def check_url(url: str, *, allow_loopback: bool = False) -> str:
    """Return a normalised http(s) URL or raise BrowserError for blocked schemes."""
    raw = (url or "").strip()
    if not raw:
        raise BrowserError("URL is empty.")
    if len(raw) > 2048:
        raise BrowserError("URL is too long.")
    scheme = urlparse(raw).scheme.lower()
    if not scheme or (scheme not in ALLOWED_SCHEMES and scheme not in BLOCKED_SCHEMES and "." in raw.split(":")[0]):
        raw = "https://" + raw
        scheme = "https"
    if scheme in BLOCKED_SCHEMES or scheme not in ALLOWED_SCHEMES:
        raise BrowserError(f"Blocked URL scheme '{scheme}:'. Only http and https are allowed.")
    parsed = urlparse(raw)
    if not parsed.netloc:
        raise BrowserError("URL has no host.")
    if parsed.username or parsed.password:
        raise BrowserError("Credentials embedded in a URL are not allowed.")
    try:
        host = (parsed.hostname or "").lower().rstrip(".")
    except ValueError:
        raise BrowserError("URL host is invalid.") from None
    if not host:
        raise BrowserError("URL has no host.")
    if host == "localhost" or host.endswith(".localhost"):
        if not allow_loopback:
            raise BrowserError("Local browser destinations require an explicit test session.")
    elif host.endswith((".local", ".internal", ".lan")):
        raise BrowserError("Private-network browser destinations are blocked.")
    else:
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            if not address.is_global and not (allow_loopback and address.is_loopback):
                raise BrowserError("Local or private-network browser destinations are blocked.")
    return raw


# ---- user-input handoff queue ---------------------------------------------------
class _Request:
    __slots__ = ("id", "kind", "prompt", "field_ref", "created", "expires", "event", "value", "status")

    def __init__(self, kind: str, prompt: str, field_ref: str | None, timeout: float):
        self.id = uuid.uuid4().hex[:12]
        self.kind = kind
        self.prompt = _clip(prompt, 500)
        self.field_ref = field_ref
        self.created = time.time()
        self.expires = self.created + timeout
        self.event = threading.Event()
        self.value: str | None = None
        self.status = "pending"

    def public(self) -> dict:
        return {"request_id": self.id, "kind": self.kind, "prompt": self.prompt, "field_ref": self.field_ref,
                "secret": self.kind in SECRET_KINDS, "created_at": self.created, "expires_at": self.expires,
                "status": self.status}


class HandoffQueue:
    def __init__(self):
        self._lock = threading.Lock()
        self._items: dict[str, _Request] = {}
        self._listeners: list[Callable[[dict], None]] = []

    def add_listener(self, fn: Callable[[dict], None]) -> None:
        """Optional push hook for the UI (called with the public request dict)."""
        self._listeners.append(fn)

    def create(self, kind: str, prompt: str, field_ref: str | None = None, timeout: float = DEFAULT_INPUT_TIMEOUT_S) -> _Request:
        if kind not in INPUT_KINDS:
            raise BrowserError(f"kind must be one of {INPUT_KINDS}")
        req = _Request(kind, prompt, field_ref, max(1.0, min(float(timeout), MAX_INPUT_TIMEOUT_S)))
        with self._lock:
            self._items[req.id] = req
        log.info("browser input requested: id=%s kind=%s", req.id, kind)
        for fn in list(self._listeners):
            try:
                fn(req.public())
            except Exception:  # pragma: no cover - UI hook failures must not break tools
                log.exception("handoff listener failed")
        return req

    def pending(self) -> list[dict]:
        now = time.time()
        with self._lock:
            return [r.public() for r in self._items.values() if r.status == "pending" and r.expires > now]

    def submit(self, request_id: str, value: str = "") -> bool:
        with self._lock:
            req = self._items.get(request_id)
            if not req or req.status != "pending":
                return False
            req.value = "" if value is None else str(value)[:MAX_TYPE_CHARS]
            req.status = "submitted"
        req.event.set()
        log.info("browser input submitted: id=%s", request_id)  # value never logged
        return True

    def cancel(self, request_id: str) -> bool:
        with self._lock:
            req = self._items.get(request_id)
            if not req or req.status != "pending":
                return False
            req.status = "cancelled"
        req.event.set()
        return True

    def cancel_all(self) -> int:
        with self._lock:
            ids = [r.id for r in self._items.values() if r.status == "pending"]
        return sum(self.cancel(i) for i in ids)

    def wait(self, req: _Request) -> tuple[str, str | None]:
        """Block until answered; returns (status, value). Removes the request and its value afterwards."""
        req.event.wait(max(0.0, req.expires - time.time()))
        with self._lock:
            if req.status == "pending":
                req.status = "timeout"
            status, value = req.status, req.value
            req.value = None
            self._items.pop(req.id, None)
        return status, value


HANDOFF = HandoffQueue()


def get_pending_requests() -> list[dict]:
    return HANDOFF.pending()


def submit_user_input(request_id: str, value: str = "") -> bool:
    return HANDOFF.submit(request_id, value)


def cancel_user_input(request_id: str) -> bool:
    return HANDOFF.cancel(request_id)


def cancel_all_user_input() -> int:
    return HANDOFF.cancel_all()


# ---- worker thread ---------------------------------------------------------------
class _Worker:
    def __init__(self):
        self._q: queue.Queue = queue.Queue()
        self.uncertain = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="tm-browser", daemon=True)
        self._thread.start()

    def _loop(self):
        while True:
            fn, fut = self._q.get()
            if fn is None:
                return
            if not fut.set_running_or_notify_cancel():
                continue
            try:
                fut.set_result(fn())
            except BaseException as exc:  # noqa: BLE001
                fut.set_exception(exc)

    def call(self, fn: Callable[[], Any], timeout: float = CALL_TIMEOUT_S) -> Any:
        if threading.current_thread() is self._thread:
            return fn()
        fut: Future = Future()
        self._q.put((fn, fut))
        try:
            return fut.result(timeout=timeout)
        except TimeoutError:
            if fut.cancel():
                raise BrowserError("Browser action timed out while queued and was cancelled before execution.") from None
            self.uncertain.set()
            raise BrowserError("Browser action timed out after starting; outcome unknown. Take a fresh snapshot before another action.") from None

    def stop(self):
        self._q.put((None, None))


# ---- page JS ---------------------------------------------------------------------
_SNAPSHOT_JS = r"""
(args) => {
  const [maxEls, startRef] = args;
  let next = startRef;
  const sel = 'a[href],button,input,textarea,select,[role=button],[role=link],[role=textbox],[role=checkbox],[role=tab],[role=menuitem],[contenteditable=true],summary';
  const vis = (el) => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const labelOf = (el) => {
    if (el.labels && el.labels.length) return el.labels[0].innerText;
    const lb = el.getAttribute('aria-labelledby');
    if (lb) { const n = document.getElementById(lb); if (n) return n.innerText; }
    return el.getAttribute('aria-label') || '';
  };
  const out = [];
  for (const el of document.querySelectorAll(sel)) {
    if (out.length >= maxEls) break;
    if (!vis(el) || el.disabled) continue;
    if (el.tagName === 'INPUT' && el.type === 'hidden') continue;
    let ref = el.getAttribute('data-tmi-ref');
    if (!ref) { ref = 'e' + (next++); el.setAttribute('data-tmi-ref', ref); }
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute('type') || '').toLowerCase();
    const role = el.getAttribute('role') || (tag === 'a' ? 'link' : tag === 'button' ? 'button' :
                  tag === 'select' ? 'combobox' : tag === 'textarea' ? 'textbox' :
                  tag === 'input' ? (['checkbox','radio','submit','button'].includes(type) ? type : 'textbox') : tag);
    const secretAttrs = [type, el.getAttribute('autocomplete'), el.name, el.id, el.placeholder,
      el.getAttribute('aria-label'), labelOf(el)].join(' ');
    const isPw = type === 'password' || /password|passcode|pwd|\bpin\b|otp|2fa|mfa|totp|one.?time|verification|security.?code|auth.?code|card|\bcc\b|cvv|cvc|expir|iban|routing|account.?number|ssn|social.?security/i.test(secretAttrs);
    let value = '';
    if (tag === 'input' || tag === 'textarea' || tag === 'select') {
      value = isPw ? (el.value ? '********' : '') : (el.value || '');
    }
    out.push({ref, role, tag, type, name: (el.getAttribute('name')||''),
      text: (tag === 'input' || tag === 'textarea' || tag === 'select') ? '' : (el.innerText || el.value || ''),
      label: labelOf(el), placeholder: el.getAttribute('placeholder') || '',
      autocomplete: el.getAttribute('autocomplete') || '', id: el.id || '',
      value, checked: (type === 'checkbox' || type === 'radio') ? !!el.checked : undefined});
  }
  // never leak password values through page text either
  return {elements: out, next, text: document.body ? document.body.innerText : ''};
}
"""

_CHALLENGE_JS = r"""
() => {
  const vis = (el) => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const frames = [...document.querySelectorAll('iframe')].map(f => (f.src || '') + ' ' + (f.title || ''));
  const captcha = frames.some(s => /recaptcha|hcaptcha|turnstile|captcha|arkose|funcaptcha/i.test(s)) ||
    [...document.querySelectorAll('[class*=captcha i],[id*=captcha i],.g-recaptcha,.h-captcha,.cf-turnstile')].some(vis);
  const inputs = [...document.querySelectorAll('input')].filter(vis);
  const pw = inputs.filter(i => i.type === 'password');
  const otp = inputs.filter(i => i.type !== 'password' && (
    (i.getAttribute('autocomplete') || '') === 'one-time-code' ||
    /otp|2fa|mfa|totp|verification|verify|security.?code|one.?time|auth.?code|\bcode\b/i.test(
      [i.name, i.id, i.placeholder, i.getAttribute('aria-label'), i.labels && i.labels[0] ? i.labels[0].innerText : ''].join(' '))));
  const user = inputs.filter(i => !pw.includes(i) && !otp.includes(i) && (
    ['email','text','tel'].includes(i.type || 'text')) && (
    /user|email|login|phone|account|identifier/i.test([i.name, i.id, i.placeholder, i.getAttribute('autocomplete'),
      i.getAttribute('aria-label'), i.labels && i.labels[0] ? i.labels[0].innerText : ''].join(' '))));
  const tag = (el) => el ? el.getAttribute('data-tmi-ref') : null;
  return {captcha, password: pw.map(tag), otp: otp.map(tag), username: user.map(tag)};
}
"""


# ---- session ---------------------------------------------------------------------
class BrowserSession:
    """One persistent Chromium context with a profile dir; all calls go via the worker."""

    def __init__(self, profile_dir: Path | None = None, headless: bool | None = None,
                 screenshot_dir: Path | None = None, handoff: HandoffQueue | None = None,
                 allow_loopback: bool = False):
        from tmi.paths import data_dir
        base = data_dir()
        self.profile_dir = Path(profile_dir or base / "browser_profile")
        self.screenshot_dir = Path(screenshot_dir or base / "media" / "screenshots")
        if headless is None:
            headless = os.environ.get("TMI_BROWSER_HEADLESS", "").lower() in ("1", "true", "yes")
        self.headless = headless
        self.handoff = handoff or HANDOFF
        self.allow_loopback = bool(allow_loopback)
        self._worker = _Worker()
        self._pw = None
        self._ctx = None
        self._page = None
        self._next_ref = 1
        self._lock = threading.Lock()

    def _launch_context(self):
        return self._pw.chromium.launch_persistent_context(
            str(self.profile_dir), headless=self.headless, viewport={"width": 1280, "height": 860},
            accept_downloads=False, args=["--disable-features=Translate"])

    # -- lifecycle (worker thread only) --
    def _ensure(self):
        if self._ctx is not None:
            try:
                _ = self._ctx.pages
                if self._page is None or self._page.is_closed():
                    pages = [p for p in self._ctx.pages if not p.is_closed()]
                    self._page = pages[-1] if pages else self._ctx.new_page()
                return self._page
            except Exception:
                self._ctx = None
        check_profile_location(self.profile_dir)
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            from tmi.browser_setup import install_help
            raise BrowserError(install_help("playwright")) from None
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        if self._pw is None:
            self._pw = sync_playwright().start()
        try:
            self._ctx = self._launch_context()
        except Exception as exc:
            if not _missing_browser(exc):
                raise
            from tmi.browser_setup import ensure_chromium
            result = ensure_chromium(ignore_bundled=True)
            if not result.get("ok"):
                raise BrowserError(result.get("detail") or "Chromium is not available.") from None
            try:
                self._pw.stop()
            except Exception:
                pass
            self._pw = sync_playwright().start()
            try:
                self._ctx = self._launch_context()
            except Exception as retry_exc:
                raise BrowserError(redact(_clip(f"Chromium is still unavailable: {retry_exc}", 400))) from None
        self._ctx.set_default_timeout(ACTION_TIMEOUT_MS)
        self._ctx.set_default_navigation_timeout(NAV_TIMEOUT_MS)
        self._ctx.route("**/*", self._route_request)
        self._ctx.on("page", self._on_page)
        self._page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
        return self._page

    def _on_page(self, page):
        self._page = page

    def _route_request(self, route):
        try:
            check_url(route.request.url, allow_loopback=self.allow_loopback)
        except BrowserError:
            route.abort()
        else:
            route.continue_()

    def run(self, fn: Callable[[Any], Any], timeout: float = CALL_TIMEOUT_S,
            *, recovery: bool = False) -> Any:
        if self._worker.uncertain.is_set() and not recovery:
            raise BrowserError("A prior browser action has an unknown outcome. Take a fresh snapshot before continuing.")
        def task():
            return fn(self._ensure())
        try:
            result = self._worker.call(task, timeout)
            if recovery:
                self._worker.uncertain.clear()
            return result
        except BrowserError:
            raise
        except Exception as exc:
            raise BrowserError(redact(_clip(f"{type(exc).__name__}: {exc}", 400))) from None

    def is_open(self) -> bool:
        return self._ctx is not None

    def close(self) -> None:
        def task():
            try:
                if self._ctx is not None:
                    self._ctx.close()
            finally:
                self._ctx = None
                self._page = None
                if self._pw is not None:
                    try:
                        self._pw.stop()
                    finally:
                        self._pw = None
        self._worker.call(task, 30)
        # A clean close leaves no half-finished action behind: a fresh launch is a known state.
        self._worker.uncertain.clear()

    def shutdown(self) -> None:
        try:
            self.close()
        finally:
            self._worker.stop()

    # -- helpers (worker thread) --
    def _loc(self, page, ref: str):
        if not re.fullmatch(r"e\d{1,6}", str(ref or "")):
            raise BrowserError(f"Invalid ref '{_clip(ref, 20)}'. Take a browser_snapshot to get refs.")
        loc = page.locator(f'[data-tmi-ref="{ref}"]')
        if loc.count() == 0:
            raise BrowserError(f"Ref {ref} not found on the current page. Take a new browser_snapshot.")
        return loc.first

    def _element_meta(self, page, ref: str) -> dict:
        return self._loc(page, ref).evaluate("""el => ({tag: el.tagName.toLowerCase(),
          type: (el.getAttribute('type') || '').toLowerCase(), role: el.getAttribute('role') || '',
          text: (el.innerText || '').slice(0, 160), label: el.getAttribute('aria-label') || '',
          name: el.getAttribute('name') || '', id: el.id || '',
          placeholder: el.getAttribute('placeholder') || '',
          autocomplete: el.getAttribute('autocomplete') || ''})""")

    @staticmethod
    def _secret_meta(meta: dict) -> bool:
        if meta.get("type") == "password" or meta.get("autocomplete") in _SECRET_AUTOCOMPLETE:
            return True
        return bool(_SECRET_FIELD.search(" ".join(str(meta.get(k, "")) for k in
                                            ("type", "label", "name", "id", "placeholder", "autocomplete"))))

    def _confirm_action(self, action: str) -> None:
        answer = self.request_user_input("confirm", f"Allow browser action: {action}?")
        if answer.get("status") != "submitted" or str(answer.get("value", "")).strip().lower() not in _AFFIRMATIVE:
            raise BrowserError("User did not approve this browser action; it was not performed.")

    def _state(self, page) -> dict:
        return {"title": _clip(page.title(), 200), "url": _clip(page.url, 500)}

    def _snapshot(self, page, max_text: int = MAX_TEXT_CHARS) -> dict:
        try:
            page.wait_for_load_state("domcontentloaded", timeout=5000)
        except Exception:
            pass
        data = page.evaluate(_SNAPSHOT_JS, [MAX_ELEMENTS, self._next_ref])
        self._next_ref = data["next"]
        elements = []
        for el in data["elements"]:
            item = {k: _clip(v) for k, v in el.items() if v not in ("", None) and k not in ("checked",)}
            if el.get("checked") is not None:
                item["checked"] = el["checked"]
            elements.append(item)
        text = data.get("text") or ""
        text = text[:max_text] + ("…[clipped]" if len(text) > max_text else "")
        return {**self._state(page), "text": text, "elements": elements, "tabs": len(page.context.pages)}

    # -- public actions (any thread) --
    def open(self, url: str) -> dict:
        target = check_url(url, allow_loopback=self.allow_loopback)
        def fn(page):
            page.goto(target, wait_until="domcontentloaded")
            return self._state(page)
        return self.run(fn)

    def snapshot(self, max_text: int = MAX_TEXT_CHARS) -> dict:
        return self.run(lambda page: self._snapshot(page, max(200, min(int(max_text), MAX_TEXT_CHARS))),
                        recovery=True)

    def screenshot(self, full_page: bool = False) -> dict:
        self.screenshot_dir.mkdir(parents=True, exist_ok=True)
        path = self.screenshot_dir / f"tm_browser_{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:6]}.png"
        def fn(page):
            page.screenshot(path=str(path), full_page=bool(full_page), timeout=ACTION_TIMEOUT_MS)
            return {"path": str(path), **self._state(page)}
        return self.run(fn)

    def click(self, ref: str, *, _preapproved: bool = False) -> dict:
        meta = self.run(lambda page: self._element_meta(page, ref))
        label = " ".join(str(meta.get(k, "")) for k in ("text", "label", "name", "id"))
        needs_approval = bool(_IRREVERSIBLE.search(label) or meta.get("type") == "submit")
        if needs_approval and not _preapproved:
            self._confirm_action(f"click '{_clip(label, 100)}'")
        def fn(page):
            if self._element_meta(page, ref) != meta:
                raise BrowserError("Target changed after inspection; take a fresh snapshot.")
            self._loc(page, ref).click(timeout=ACTION_TIMEOUT_MS)
            try:
                page.wait_for_load_state("domcontentloaded", timeout=5000)
            except Exception:
                pass
            return {"clicked": ref, **self._state(page)}
        return self.run(fn)

    def type(self, ref: str, text: str, secret: bool = False, submit: bool = False,
             *, _handoff: bool = False, _preapproved: bool = False) -> dict:
        value = "" if text is None else str(text)
        if len(value) > MAX_TYPE_CHARS:
            raise BrowserError(f"Text longer than {MAX_TYPE_CHARS} characters.")
        meta = self.run(lambda page: self._element_meta(page, ref))
        if self._secret_meta(meta) and not _handoff:
            raise BrowserError("Secret field requires direct user handoff; browser_type cannot fill it.")
        label = " ".join(str(meta.get(k, "")) for k in ("label", "name", "id", "placeholder"))
        if submit and (meta.get("tag") == "textarea" or _COMPOSER.search(label)) and not _preapproved:
            self._confirm_action(f"submit text in '{_clip(label, 100)}'")
        def fn(page):
            if self._element_meta(page, ref) != meta:
                raise BrowserError("Target changed after inspection; take a fresh snapshot.")
            loc = self._loc(page, ref)
            loc.fill(value, timeout=ACTION_TIMEOUT_MS)
            if submit:
                loc.press("Enter", timeout=ACTION_TIMEOUT_MS)
            return {"typed_into": ref, "chars": len(value), "secret": bool(secret), **self._state(page)}
        try:
            return self.run(fn)
        except BrowserError as exc:
            msg = str(exc).replace(value, "****") if value else str(exc)
            raise BrowserError(redact(msg)) from None

    def press(self, key: str, *, _preapproved: bool = False) -> dict:
        key = _clip(key, 40)
        if not re.fullmatch(r"[A-Za-z0-9+_ ]{1,40}", key):
            raise BrowserError("Invalid key name.")
        if key.lower() in ("enter", "control+enter", "meta+enter") and not _preapproved:
            self._confirm_action(f"press {key} on the current page")
        def fn(page):
            page.keyboard.press(key)
            return {"pressed": key, **self._state(page)}
        return self.run(fn)

    def scroll(self, direction: str = "down", amount: int = 600) -> dict:
        dy = max(-5000, min(5000, int(amount)))
        dy = -abs(dy) if direction == "up" else abs(dy)
        def fn(page):
            page.mouse.wheel(0, dy)
            page.wait_for_timeout(250)
            return {"scrolled": dy, **self._state(page)}
        return self.run(fn)

    def wait(self, seconds: float | None = None, selector: str | None = None) -> dict:
        def fn(page):
            if selector:
                page.wait_for_selector(selector, timeout=int(MAX_WAIT_S * 1000))
            else:
                page.wait_for_timeout(int(max(0.0, min(float(seconds or 1.0), MAX_WAIT_S)) * 1000))
            return self._state(page)
        return self.run(fn, timeout=MAX_WAIT_S + 15)

    def back(self) -> dict:
        def fn(page):
            page.go_back(wait_until="domcontentloaded")
            return self._state(page)
        return self.run(fn)

    def tabs(self) -> dict:
        def fn(page):
            pages = [p for p in page.context.pages if not p.is_closed()]
            return {"tabs": [{"index": i, "title": _clip(p.title(), 120), "url": _clip(p.url, 300), "active": p is self._page}
                             for i, p in enumerate(pages)]}
        return self.run(fn)

    def switch_tab(self, index: int) -> dict:
        def fn(page):
            pages = [p for p in page.context.pages if not p.is_closed()]
            if not 0 <= int(index) < len(pages):
                raise BrowserError("No tab with that index.")
            self._page = pages[int(index)]
            self._page.bring_to_front()
            return self._state(self._page)
        return self.run(fn)

    def new_tab(self, url: str | None = None) -> dict:
        target = check_url(url, allow_loopback=self.allow_loopback) if url else None
        def fn(page):
            p = page.context.new_page()
            self._page = p
            if target:
                p.goto(target, wait_until="domcontentloaded")
            return self._state(p)
        return self.run(fn)

    def close_tab(self, index: int | None = None) -> dict:
        def fn(page):
            pages = [p for p in page.context.pages if not p.is_closed()]
            victim = page if index is None else (pages[int(index)] if 0 <= int(index) < len(pages) else None)
            if victim is None:
                raise BrowserError("No tab with that index.")
            if len(pages) == 1:
                victim.goto("about:blank")
                return {"closed": False, "note": "Last tab kept open (cleared)."}
            victim.close()
            rest = [p for p in page.context.pages if not p.is_closed()]
            self._page = rest[-1]
            return {"closed": True, **self._state(self._page)}
        return self.run(fn)

    def bring_to_front(self) -> None:
        self.run(lambda page: page.bring_to_front())

    def detect(self) -> dict:
        def fn(page):
            self._snapshot(page, 200)  # assigns refs
            return page.evaluate(_CHALLENGE_JS)
        return self.run(fn)

    # -- handoff (calling thread blocks, worker stays free) --
    def request_user_input(self, kind: str, prompt: str, field_ref: str | None = None,
                           timeout: float = DEFAULT_INPUT_TIMEOUT_S, submit: bool = False) -> dict:
        if kind == "captcha":
            try:
                self.bring_to_front()
            except BrowserError:
                pass
            prompt = prompt or "Please solve the CAPTCHA in the TM Browser window, then confirm here."
            field_ref = None  # never auto-solve or type into a captcha
        req = self.handoff.create(kind, prompt, field_ref, timeout)
        status, value = self.handoff.wait(req)
        result: dict[str, Any] = {"request_id": req.id, "kind": kind, "status": status}
        if status != "submitted":
            return result
        try:
            if field_ref:
                self.type(field_ref, value or "", secret=kind in SECRET_KINDS, submit=submit,
                          _handoff=True, _preapproved=True)
                result["typed_into"] = field_ref
            elif kind not in SECRET_KINDS and kind != "captcha":
                result["value"] = _clip(value, 1000)
            elif kind in SECRET_KINDS:
                result["note"] = "Secret received but no field_ref was given, so it was discarded."
        finally:
            value = None
        return result


# ---- login assist ----------------------------------------------------------------
def login_assist(session: BrowserSession, site_url: str, timeout: float = DEFAULT_INPUT_TIMEOUT_S,
                 max_challenges: int = 3) -> dict:
    steps: list[str] = []
    if site_url:
        session.open(site_url)
        steps.append("opened")
    session.wait(seconds=1)
    det = session.detect()

    if det["captcha"]:
        r = session.request_user_input("captcha", "", timeout=timeout)
        steps.append(f"captcha:{r['status']}")
        if r["status"] != "submitted":
            return _login_result(session, "cancelled" if r["status"] == "cancelled" else "timeout", steps)
        det = session.detect()

    if det["username"] and not det["password"]:
        # two-step login (username page first)
        r = session.request_user_input("text", "Enter your username / email / phone for this site.",
                                       det["username"][0], timeout, submit=True)
        steps.append(f"username:{r['status']}")
        if r["status"] != "submitted":
            return _login_result(session, r["status"], steps)
        session.wait(seconds=2)
        det = session.detect()
    elif det["username"]:
        r = session.request_user_input("text", "Enter your username / email / phone for this site.",
                                       det["username"][0], timeout)
        steps.append(f"username:{r['status']}")
        if r["status"] != "submitted":
            return _login_result(session, r["status"], steps)

    if det["password"]:
        r = session.request_user_input("password", "Enter your password for this site.",
                                       det["password"][0], timeout, submit=True)
        steps.append(f"password:{r['status']}")
        if r["status"] != "submitted":
            return _login_result(session, r["status"], steps)
        session.wait(seconds=2)
    elif not det["otp"]:
        return _login_result(session, "no_login_form", steps)

    for _ in range(max_challenges):
        det = session.detect()
        if det["captcha"]:
            r = session.request_user_input("captcha", "", timeout=timeout)
            steps.append(f"captcha:{r['status']}")
            if r["status"] != "submitted":
                return _login_result(session, r["status"], steps)
            session.wait(seconds=1)
            continue
        if det["otp"]:
            r = session.request_user_input("otp", "Enter the verification / 2FA code sent to you.",
                                           det["otp"][0], timeout, submit=True)
            steps.append(f"otp:{r['status']}")
            if r["status"] != "submitted":
                return _login_result(session, r["status"], steps)
            session.wait(seconds=2)
            continue
        break
    det = session.detect()
    challenged = det["captcha"] or det["otp"] or det["password"]
    return _login_result(session, "still_challenged" if challenged else "logged_in", steps)


def _login_result(session: BrowserSession, state: str, steps: list[str]) -> dict:
    try:
        info = session.run(session._state)
    except BrowserError:
        info = {}
    note = ("Login form gone; looks logged in (best-effort)." if state == "logged_in"
            else "Login not completed; take a browser_snapshot to check.")
    return {"state": state, "steps": steps, **info, "note": note}


# ---- singleton + tool handlers ---------------------------------------------------
_SESSION: BrowserSession | None = None
_SESSION_LOCK = threading.Lock()


def get_session() -> BrowserSession:
    global _SESSION
    with _SESSION_LOCK:
        if _SESSION is None:
            # Loopback (localhost / 127.0.0.1) stays blocked unless the owner explicitly starts a
            # local test session with TMI_BROWSER_ALLOW_LOOPBACK=1 (e.g. a fake login page E2E).
            loop = os.environ.get("TMI_BROWSER_ALLOW_LOOPBACK", "").lower() in ("1", "true", "yes")
            _SESSION = BrowserSession(allow_loopback=loop)
        return _SESSION


def set_session(session: BrowserSession | None) -> None:
    """Testing / integration hook to inject a session (e.g. headless)."""
    global _SESSION
    with _SESSION_LOCK:
        _SESSION = session


def _wrap(fn):
    def handler(ctx, args):
        args = args or {}
        try:
            return {"ok": True, **fn(get_session(), args)}
        except BrowserError as exc:
            return {"ok": False, "error": redact(str(exc))}
    return handler


def _close(s: BrowserSession, a):
    s.close()
    return {"closed": True}


def _tabs(s: BrowserSession, a):
    action = a.get("action", "list")
    if action == "switch":
        return s.switch_tab(int(a.get("index", 0)))
    if action == "close":
        return s.close_tab(a.get("index"))
    if action == "new":
        return s.new_tab(a.get("url"))
    return s.tabs()


def _req(s: BrowserSession, a):
    return s.request_user_input(a.get("kind", "text"), a.get("prompt", ""), a.get("field_ref"),
                                float(a.get("timeout", DEFAULT_INPUT_TIMEOUT_S)), bool(a.get("submit", False)))


_S = lambda **p: {"type": "object", "properties": p}  # noqa: E731
_REF = {"type": "string", "description": "Element ref (e.g. 'e12') from browser_snapshot."}

TOOLS = [
    {"name": "browser_open", "description": "Open a URL (http/https only) in the persistent TM Browser window.",
     "parameters": {**_S(url={"type": "string"}), "required": ["url"]}, "handler": _wrap(lambda s, a: s.open(a["url"]))},
    {"name": "browser_snapshot", "description": "Read the current page: title, url, clipped visible text and interactive elements with refs. Password values are masked.",
     "parameters": _S(max_text={"type": "integer", "default": MAX_TEXT_CHARS}),
     "handler": _wrap(lambda s, a: s.snapshot(a.get("max_text", MAX_TEXT_CHARS)))},
    {"name": "browser_screenshot", "description": "Save a PNG of the page under data/media/screenshots and return its path.",
     "parameters": _S(full_page={"type": "boolean", "default": False}),
     "handler": _wrap(lambda s, a: s.screenshot(bool(a.get("full_page"))))},
    {"name": "browser_click", "description": "Click an element by ref.",
     "parameters": {**_S(ref=_REF), "required": ["ref"]}, "handler": _wrap(lambda s, a: s.click(a["ref"]))},
    {"name": "browser_type", "description": "Fill text into an element by ref. Never use for passwords/OTP: use browser_request_user_input instead.",
     "parameters": {**_S(ref=_REF, text={"type": "string"}, secret={"type": "boolean", "default": False},
                        submit={"type": "boolean", "default": False}), "required": ["ref", "text"]},
     "handler": _wrap(lambda s, a: s.type(a["ref"], a.get("text", ""), bool(a.get("secret")), bool(a.get("submit"))))},
    {"name": "browser_press", "description": "Press a key (e.g. Enter, Tab, Escape, Control+A).",
     "parameters": {**_S(key={"type": "string"}), "required": ["key"]}, "handler": _wrap(lambda s, a: s.press(a["key"]))},
    {"name": "browser_scroll", "description": "Scroll the page up or down.",
     "parameters": _S(direction={"type": "string", "enum": ["up", "down"], "default": "down"},
                      amount={"type": "integer", "default": 600}),
     "handler": _wrap(lambda s, a: s.scroll(a.get("direction", "down"), a.get("amount", 600)))},
    {"name": "browser_wait", "description": f"Wait up to {int(MAX_WAIT_S)}s, or until a CSS selector appears.",
     "parameters": _S(seconds={"type": "number"}, selector={"type": "string"}),
     "handler": _wrap(lambda s, a: s.wait(a.get("seconds"), a.get("selector")))},
    {"name": "browser_back", "description": "Go back in history.", "parameters": _S(),
     "handler": _wrap(lambda s, a: s.back())},
    {"name": "browser_tabs", "description": "List, switch, open or close tabs.",
     "parameters": _S(action={"type": "string", "enum": ["list", "switch", "close", "new"], "default": "list"},
                      index={"type": "integer"}, url={"type": "string"}),
     "handler": _wrap(_tabs)},
    {"name": "browser_close", "description": "Close the TM Browser (profile/cookies are kept).", "parameters": _S(),
     "handler": _wrap(_close)},
    {"name": "browser_request_user_input",
     "description": ("Pause and ask the user in the app UI for a password, OTP/2FA code, text, CAPTCHA solve or confirmation. "
                     "With field_ref the value is typed directly into the page and NOT returned to you. "
                     "For captcha the user solves it manually in the window."),
     "parameters": {**_S(kind={"type": "string", "enum": list(INPUT_KINDS)}, prompt={"type": "string"}, field_ref=_REF,
                        submit={"type": "boolean", "default": False, "description": "Press Enter after typing."},
                        timeout={"type": "number", "default": DEFAULT_INPUT_TIMEOUT_S}),
                    "required": ["kind", "prompt"]},
     "handler": _wrap(_req)},
    {"name": "browser_login_assist",
     "description": "Open a site's login page and walk through login, asking the user for username, password, OTP and CAPTCHA via the UI.",
     "parameters": {**_S(site_url={"type": "string"}, timeout={"type": "number", "default": DEFAULT_INPUT_TIMEOUT_S}),
                    "required": ["site_url"]},
     "handler": _wrap(lambda s, a: login_assist(s, a["site_url"], float(a.get("timeout", DEFAULT_INPUT_TIMEOUT_S))))},
]
