"""Urllib transport used only after the spend gate opens. Tests pass their own transport."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass


@dataclass
class HttpResponse:
    status: int
    headers: dict
    body: bytes


def urllib_transport(method: str, url: str, headers: dict, body: bytes | None, timeout: float) -> HttpResponse:
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = response.read()
            return HttpResponse(response.status, {k.lower(): v for k, v in response.headers.items()}, payload)
    except urllib.error.HTTPError as exc:
        payload = exc.read()
        return HttpResponse(exc.code, {k.lower(): v for k, v in exc.headers.items()}, payload)


def decode_json(response: HttpResponse) -> dict:
    if not response.body:
        return {}
    try:
        data = json.loads(response.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Response was not JSON (HTTP {response.status})") from exc
    if not isinstance(data, dict):
        return {"value": data}
    return data
