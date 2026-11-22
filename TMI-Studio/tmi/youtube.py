"""YouTube Data API v3 upload. Privacy is a literal, and only from this command."""

from __future__ import annotations

import json

from tmi.errors import MissingCredential, PrivacyError, ProviderError
from tmi.http_client import decode_json
from tmi.redact import redact

UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REQUIRED_PRIVACY = "private"


def assert_private(privacy: str | None) -> None:
    if privacy != REQUIRED_PRIVACY:
        raise PrivacyError(
            "YouTube upload refused. Pass --privacy private. "
            "public, unlisted, omitted, and any other value are not sent."
        )


def build_insert_body(*, title: str, description: str, tags: list[str]) -> dict:
    return {
        "snippet": {
            "title": title[:100],
            "description": description[:5000],
            "tags": tags[:30],
            "categoryId": "22",
        },
        "status": {"privacyStatus": "private"},
    }


def refresh_access_token(settings, transport) -> str:
    if settings.key("YOUTUBE_ACCESS_TOKEN"):
        return settings.key("YOUTUBE_ACCESS_TOKEN")
    client_id = settings.key("YOUTUBE_CLIENT_ID")
    secret = settings.key("YOUTUBE_CLIENT_SECRET")
    refresh = settings.key("YOUTUBE_REFRESH_TOKEN")
    if not (client_id and secret and refresh):
        raise MissingCredential(
            "YouTube credentials are missing. Set YOUTUBE_ACCESS_TOKEN or the client id, "
            "client secret, and refresh token. No upload was sent."
        )
    form = urllib_form(
        {
            "client_id": client_id,
            "client_secret": secret,
            "refresh_token": refresh,
            "grant_type": "refresh_token",
        }
    )
    response = transport(
        "POST",
        TOKEN_URL,
        {"Content-Type": "application/x-www-form-urlencoded"},
        form,
        60,
    )
    if response.status >= 400:
        raise ProviderError(redact("YouTube token refresh failed. No video was uploaded.", settings.secret_values()))
    data = decode_json(response)
    token = data.get("access_token")
    if not token:
        raise ProviderError("Token response had no access_token. No video was uploaded.")
    return token


def start_resumable_upload(settings, gate, transport, *, video_path, title, description, tags, privacy, approval_id, episode_id):
    """Open a resumable session. The body privacyStatus is the literal private."""
    assert_private(privacy)
    from pathlib import Path

    path = Path(video_path)
    if not path.is_file():
        raise ProviderError(f"Video file does not exist: {path.name}. Nothing was uploaded.")
    body = build_insert_body(title=title, description=description, tags=tags)
    if body["status"]["privacyStatus"] != "private":
        raise PrivacyError("Internal privacy check failed. Nothing was uploaded.")
    estimate = float(settings.estimates.get("youtube") or 0)

    def call():
        token = refresh_access_token(settings, transport)
        raw = json.dumps(body).encode("utf-8")
        headers = {
            "Authorization": "Bearer " + token,
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Type": "video/mp4",
            "X-Upload-Content-Length": str(path.stat().st_size),
        }
        response = transport("POST", UPLOAD_URL, headers, raw, 60)
        if response.status not in (200, 201):
            snippet = response.body[:300].decode("utf-8", errors="replace")
            raise ProviderError(redact(f"YouTube session HTTP {response.status}: {snippet}", settings.secret_values()))
        location = response.headers.get("location")
        if not location:
            raise ProviderError("YouTube did not return an upload Location. The video file was not sent.")
        put = transport(
            "PUT",
            location,
            {"Authorization": "Bearer " + token, "Content-Type": "video/mp4"},
            path.read_bytes(),
            600,
        )
        if put.status not in (200, 201):
            snippet = put.body[:300].decode("utf-8", errors="replace")
            raise ProviderError(redact(f"YouTube PUT HTTP {put.status}: {snippet}", settings.secret_values()))
        uploaded = decode_json(put) if put.body else {}
        returned = ((uploaded.get("status") or {}).get("privacyStatus"))
        if returned and returned != "private":
            raise PrivacyError(
                "YouTube returned a privacyStatus other than private. "
                "Check the video in YouTube Studio and set it to Private."
            )
        return {
            "video_id": uploaded.get("id"),
            "privacyStatus": "private",
            "bytes_posted": True,
        }

    return gate.run_paid(
        provider="youtube",
        operation="upload_session",
        estimate_usd=estimate,
        approval_id=approval_id,
        episode_id=episode_id,
        call=call,
    )


def urllib_form(fields: dict[str, str]) -> bytes:
    from urllib.parse import urlencode

    return urlencode(fields).encode("utf-8")
