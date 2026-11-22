"""Mask secrets before they reach the terminal, logs, or the GUI."""

from __future__ import annotations

import re

_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"sk-proj-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"AIza[0-9A-Za-z\-_]{8,}"),
    re.compile(r"tvly-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"xi-api-key\s*[:=]\s*\S+", re.IGNORECASE),
    re.compile(r"Bearer\s+[A-Za-z0-9\-_\.]{12,}", re.IGNORECASE),
)


def mask(value: str | None) -> str:
    if not value:
        return ""
    text = str(value)
    if len(text) <= 4:
        return "****"
    return "****" + text[-4:]


def redact(text: str, secrets: list[str] | None = None) -> str:
    if text is None:
        return ""
    out = str(text)
    for secret in secrets or []:
        if secret and len(secret) >= 4 and secret in out:
            out = out.replace(secret, mask(secret))
    for pattern in _PATTERNS:
        out = pattern.sub("****", out)
    return out
