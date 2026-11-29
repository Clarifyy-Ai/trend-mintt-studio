"""Hands-free voice mode helpers (free, local).

* Spoken-command interpretation for approvals/stop (English + Telugu), with strict rules:
  - paid approvals need the exact amount phrase ("approve 4 cents");
  - confirm cards (post/send/delete/patch) need the card to have been read aloud first;
  - password / OTP / API-key handoffs NEVER accept voice: the user must type into the box.
* Local faster-whisper model management: download/cache under the data dir with progress,
  one cached WhisperModel per process, language auto-detected but limited to English/Telugu.
"""

from __future__ import annotations

import os
import re
import threading
import unicodedata
from pathlib import Path

# ---------------------------------------------------------------- command parsing
STOP_WORDS = ("stop", "stop it", "stop now", "be quiet", "quiet", "shut up", "aapu", "apu", "ఆపు", "ఆపండి", "ఆగు")
APPROVE_WORDS = ("approve", "approved", "yes", "yes do it", "do it", "go ahead", "confirm", "confirmed", "okay",
                 "ok", "sure", "proceed", "avunu", "sare", "అవును", "సరే", "చెయ్యి", "చేయండి")
DENY_WORDS = ("deny", "denied", "no", "cancel", "don't", "do not", "reject", "skip", "nope", "never mind",
              "vaddu", "kadu", "వద్దు", "వద్దూ", "కాదు", "రద్దు")
SECRET_KINDS = {"secret", "password", "otp", "2fa", "mfa", "card", "captcha"}

_UNITS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
          "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
          "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "a": 1, "an": 1}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
         "ninety": 90}


def normalize(text: str) -> str:
    t = unicodedata.normalize("NFC", str(text or "")).lower()
    t = t.replace("’", "'")
    t = re.sub(r"[^\w\s'$.ఀ-౿]", " ", t)  # keep Telugu block, $ and decimals
    t = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", t)  # drop sentence dots, keep 0.04
    return re.sub(r"\s+", " ", t).strip()


def _words_to_digits(t: str) -> str:
    words = t.split()
    out, i = [], 0
    while i < len(words):
        w = words[i]
        if w in _TENS:
            n = _TENS[w]
            if i + 1 < len(words) and words[i + 1] in _UNITS and _UNITS[words[i + 1]] < 10 and words[i + 1] not in ("a", "an"):
                n += _UNITS[words[i + 1]]
                i += 1
            out.append(str(n))
        elif w in _UNITS and (w not in ("a", "an") or (i + 1 < len(words) and words[i + 1] in ("cent", "dollar"))):
            out.append(str(_UNITS[w]))
        else:
            out.append(w)
        i += 1
    return " ".join(out)


def _has_phrase(t: str, phrases) -> bool:
    for p in phrases:
        if re.search(r"(?<![\wఀ-౿])" + re.escape(p) + r"(?![\wఀ-౿])", t):
            return True
    return False


def required_cents(amount_usd) -> int:
    return max(1, int(round(float(amount_usd or 0) * 100)))


def amount_phrase(amount_usd) -> str:
    cents = required_cents(amount_usd)
    dollars, rest = divmod(cents, 100)
    if not dollars:
        return f"{rest} cent" + ("s" if rest != 1 else "")
    s = f"{dollars} dollar" + ("s" if dollars != 1 else "")
    return s + (f" {rest} cent" + ("s" if rest != 1 else "") if rest else "")


def spoken_cents(text: str) -> set[int]:
    """All money amounts (in cents) mentioned in an utterance."""
    t = _words_to_digits(normalize(text)).replace(" and ", " ")
    found: set[int] = set()
    for m in re.finditer(r"\$\s?(\d+(?:\.\d{1,2})?)", t):
        found.add(int(round(float(m.group(1)) * 100)))
    for m in re.finditer(r"(\d+(?:\.\d{1,2})?) dollars?(?: (\d+) cents?)?", t):
        found.add(int(round(float(m.group(1)) * 100)) + int(m.group(2) or 0))
    for m in re.finditer(r"(\d+(?:\.\d+)?) cents?", t):
        found.add(int(round(float(m.group(1)))))
    return found


def is_stop(text: str) -> bool:
    t = normalize(text)
    return bool(t) and len(t.split()) <= 4 and _has_phrase(t, STOP_WORDS)


def interpret(text: str, pending: dict | None = None, card_read: bool = False) -> dict:
    """Map an utterance to {action: stop|approve|deny|type_required|need_amount|need_read|none|say, say?}."""
    t = normalize(text)
    kind = str((pending or {}).get("kind") or "").lower()
    if pending and kind in SECRET_KINDS:
        return {"action": "type_required",
                "say": "Please type it in the box. I never take passwords, codes or keys by voice."}
    if pending:
        deny = _has_phrase(t, DENY_WORDS)
        approve = _has_phrase(t, APPROVE_WORDS)
        if deny:  # any refusal word wins over approval words ("no, don't approve")
            return {"action": "deny"}
        if is_stop(text):
            return {"action": "stop"}
        if not approve:
            return {"action": "none"}
        if kind == "spend":
            amount = ((pending.get("approval") or {}).get("amount_usd")
                      if pending.get("approval") is not None else pending.get("amount_usd"))
            need = required_cents(amount)
            if need not in spoken_cents(text) or not _has_phrase(t, ("approve", "approved", "avunu", "అవును")):
                return {"action": "need_amount", "say": f"To approve this paid call, say: approve {amount_phrase(amount)}."}
            return {"action": "approve"}
        if not card_read:
            return {"action": "need_read", "say": "Let me read the whole card first."}
        return {"action": "approve"}
    if is_stop(text):
        return {"action": "stop"}
    return {"action": "none"}


def _strip_md(s: str) -> str:
    s = re.sub(r"```.*?```", " code block omitted. ", str(s or ""), flags=re.S)
    s = re.sub(r"[`*_#>|]", " ", s)
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
    return re.sub(r"\s+", " ", s).strip()


def card_speech(pending: dict) -> str:
    kind = str(pending.get("kind") or "").lower()
    if kind in SECRET_KINDS:
        return "This needs a password, code or key. Please type it in the box. Voice is paused until you submit."
    if kind == "spend":
        a = pending.get("approval") or pending
        amt = a.get("amount_usd")
        return (f"Approval needed. Paid call: {a.get('provider', '')} {a.get('operation', '')}. "
                f"{_strip_md(a.get('note', ''))[:300]}. Estimated cost {amount_phrase(amt)}. "
                f"To approve say: approve {amount_phrase(amt)}. Or say deny.")
    detail = _strip_md(pending.get("detail", ""))
    if len(detail) > 1200:
        detail = detail[:1200] + ". The rest is on screen"
    return (f"Please confirm. {_strip_md(pending.get('title') or 'Confirm this action')}. "
            f"{detail + '. ' if detail else ''}Say approve to go ahead, or deny.")


def speech_text(text: str, limit: int = 1500) -> str:
    s = _strip_md(text)
    return s if len(s) <= limit else s[:limit].rsplit(" ", 1)[0] + ". The rest is on screen."


# ---------------------------------------------------------------- local faster-whisper
MODEL_REPOS = {"tiny": "Systran/faster-whisper-tiny", "base": "Systran/faster-whisper-base",
               "small": "Systran/faster-whisper-small", "medium": "Systran/faster-whisper-medium"}
MODEL_BYTES = {"tiny": 75_000_000, "base": 145_000_000, "small": 484_000_000, "medium": 1_530_000_000}
_STATE = {"root": None, "downloading": False, "error": "", "model": None, "model_name": ""}
_LOCK = threading.Lock()


def set_root(data_dir) -> None:
    _STATE["root"] = Path(data_dir) / "models" / "whisper"


def model_dir(name: str) -> Path | None:
    return (_STATE["root"] / name) if _STATE["root"] else None


def model_ready(name: str) -> bool:
    d = model_dir(name)
    return bool(d and (d / "model.bin").is_file() and (d / "config.json").is_file()
                and not _STATE["downloading"])


def _dir_bytes(d: Path) -> int:
    try:
        return sum(p.stat().st_size for p in d.rglob("*") if p.is_file())
    except OSError:
        return 0


def status(name: str) -> dict:
    import importlib.util
    installed = importlib.util.find_spec("faster_whisper") is not None
    d = model_dir(name)
    have = _dir_bytes(d) if d and d.exists() else 0
    total = MODEL_BYTES.get(name, 500_000_000)
    return {"installed": installed, "model": name, "ready": model_ready(name), "downloading": _STATE["downloading"],
            "progress": 1.0 if model_ready(name) else min(0.99, have / total), "bytes": have, "total": total,
            "error": _STATE["error"], "path": str(d) if d else ""}


def prepare(name: str, downloader=None) -> dict:
    """Start downloading the model in the background (idempotent)."""
    if name not in MODEL_REPOS:
        raise ValueError("Unknown whisper model")
    with _LOCK:
        if _STATE["downloading"] or model_ready(name):
            return status(name)
        _STATE["downloading"], _STATE["error"] = True, ""

    def work():
        try:
            d = model_dir(name)
            d.mkdir(parents=True, exist_ok=True)
            if downloader:
                downloader(MODEL_REPOS[name], d)
            else:
                from huggingface_hub import snapshot_download
                snapshot_download(MODEL_REPOS[name], local_dir=str(d),
                                  allow_patterns=["config.json", "model.bin", "tokenizer.json", "vocabulary.*",
                                                  "preprocessor_config.json"])
        except Exception as exc:  # noqa: BLE001
            _STATE["error"] = str(exc)[:300]
        finally:
            _STATE["downloading"] = False

    threading.Thread(target=work, daemon=True, name="whisper-download").start()
    return status(name)


def get_model(name: str):  # pragma: no cover - needs the package
    from faster_whisper import WhisperModel
    with _LOCK:
        if _STATE["model"] is not None and _STATE["model_name"] == name:
            return _STATE["model"]
        src = str(model_dir(name)) if model_ready(name) else name
        root = str(_STATE["root"]) if _STATE["root"] else None
        _STATE["model"] = WhisperModel(src, device="cpu", compute_type="int8", cpu_threads=os.cpu_count() or 0,
                                       download_root=None if model_ready(name) else root)
        _STATE["model_name"] = name
        return _STATE["model"]


def transcribe_local(path, language, model_name: str) -> dict:  # pragma: no cover - needs the package
    """language None -> auto, but restricted to English/Telugu (the owner's languages)."""
    model = get_model(model_name)

    def run(lang):
        segments, info = model.transcribe(str(path), language=lang, vad_filter=True, beam_size=1,
                                          without_timestamps=True)
        return " ".join(seg.text.strip() for seg in segments).strip(), info

    text, info = run(language or None)
    if not language and info.language not in ("en", "te"):
        scores = dict(info.all_language_probs or [])
        lang = "te" if scores.get("te", 0) > scores.get("en", 0) else "en"
        text, info = run(lang)
    return {"text": text, "language": info.language or language or "en"}
