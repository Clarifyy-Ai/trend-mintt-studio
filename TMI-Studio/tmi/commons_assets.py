"""Review-first Wikimedia Commons still discovery and explicit local import.

Commons metadata is a lead, not proof of rights, visual accuracy, or absence of
watermarks. Nothing here marks an episode or an asset publish-ready.
"""

from __future__ import annotations

import hashlib
import html
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlencode, urlparse

from tmi import __version__
from tmi.http_client import decode_json
from tmi.manifest_builder import ManifestBuilder
from tmi.pipeline import episode_paths, load_episode
from tmi.util import now, read_json, write_json

API = "https://commons.wikimedia.org/w/api.php"
MAX_DOWNLOAD_BYTES = 25_000_000
USER_AGENT = f"TMIStudio/{__version__} (owner-operated documentary desk)"


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def _plain(value: object) -> str:
    parser = _Text()
    parser.feed(str(value or ""))
    return re.sub(r"\s+", " ", html.unescape(" ".join(parser.parts))).strip()


def _meta(meta: dict, key: str) -> str:
    return _plain((meta.get(key) or {}).get("value"))


def _commons_upload_url(value: str) -> bool:
    parsed = urlparse(value)
    return parsed.scheme == "https" and parsed.hostname == "upload.wikimedia.org" and not parsed.username


def _reusable_label(label: str) -> bool:
    value = label.casefold().strip()
    return value.startswith(("cc by", "cc-by", "cc0", "public domain", "pd-"))


def discover_commons(ctx, episode_id: str, *, scene_id: str, query: str, limit: int = 8) -> dict:
    """Save candidate metadata from one free Commons API search. No download."""
    load_episode(ctx, episode_id)
    root = episode_paths(ctx.settings.data_dir, episode_id)["root"]
    supplied = read_json(root / "owner_input.json", default={}) or {}
    if scene_id not in {row.get("scene_id") for row in supplied.get("scenes", [])}:
        raise ValueError("Choose a scene from the reviewed scene plan")
    if not query.strip() or not 1 <= limit <= 12:
        raise ValueError("Enter a search query and request 1–12 results")
    params = {
        "action": "query", "format": "json", "formatversion": "2", "generator": "search",
        "gsrsearch": query.strip(), "gsrnamespace": "6", "gsrlimit": str(limit),
        "prop": "imageinfo", "iiprop": "url|mime|size|extmetadata", "iiurlwidth": "1920",
    }
    response = ctx.transport("GET", API + "?" + urlencode(params),
                             {"User-Agent": USER_AGENT,
                              "Accept": "application/json"}, None, 60)
    if response.status >= 400:
        raise ValueError(f"Commons search failed with HTTP {response.status}")
    pages = (decode_json(response).get("query") or {}).get("pages") or []
    if isinstance(pages, dict):
        pages = list(pages.values())
    candidates = []
    for page in pages:
        info = (page.get("imageinfo") or [{}])[0]
        meta = info.get("extmetadata") or {}
        image_url = str(info.get("thumburl") or info.get("url") or "")
        file_page = str(info.get("descriptionurl") or "")
        if info.get("mime") not in ("image/jpeg", "image/png", "image/webp"):
            continue
        page_url = urlparse(file_page)
        if not _commons_upload_url(image_url) or page_url.scheme != "https" or page_url.hostname != "commons.wikimedia.org":
            continue
        licence = _meta(meta, "LicenseShortName") or _meta(meta, "License")
        candidates.append({
            "candidate_id": "commons-" + hashlib.sha256(file_page.encode()).hexdigest()[:12],
            "scene_id": scene_id, "title": _plain(page.get("title")),
            "file_page": file_page, "image_url": image_url,
            "licence": licence, "licence_url": _meta(meta, "LicenseUrl"),
            "artist": _meta(meta, "Artist"), "credit": _meta(meta, "Credit"),
            "attribution_required": _meta(meta, "AttributionRequired"),
            "copyrighted": _meta(meta, "Copyrighted"),
            "reusable_label": _reusable_label(licence),
            "reviewed": False, "watermark_checked": False,
        })
    file = root / "commons_candidates.json"
    current = read_json(file, default={}) or {}
    current[scene_id] = {"query": query.strip(), "retrieved_at": now(), "candidates": candidates,
                         "note": "Open every file page; verify licence, attribution and watermark before import."}
    write_json(file, current)
    return {"scene_id": scene_id, "candidate_count": len(candidates), "file": str(file), "paid_calls": 0}


def import_commons_candidate(ctx, episode_id: str, *, scene_id: str, candidate_id: str,
                             source_id: str, licence_id: str, licence_text: str,
                             file_page_reviewed: bool, watermark_checked: bool) -> dict:
    """Download one explicitly reviewed still and map it to a scene manifest."""
    if not file_page_reviewed or not watermark_checked:
        raise ValueError("Review the file page, licence and image watermark before importing")
    root = episode_paths(ctx.settings.data_dir, episode_id)["root"]
    data = read_json(root / "commons_candidates.json", default={}) or {}
    candidates = (data.get(scene_id) or {}).get("candidates") or []
    candidate = next((row for row in candidates if row.get("candidate_id") == candidate_id), None)
    if not candidate:
        raise ValueError("Unknown Commons candidate for this scene")
    if not candidate.get("reusable_label") or not licence_text.strip():
        raise ValueError("This candidate needs a reviewable CC/PD licence and explicit licence terms")
    if not _commons_upload_url(candidate["image_url"]):
        raise ValueError("Commons download URL must use upload.wikimedia.org")
    supplied = read_json(root / "owner_input.json", default={}) or {}
    source = next((row for row in supplied.get("sources", []) if row.get("source_id") == source_id), None)
    if not source or not source.get("reviewed") or source.get("url", "").rstrip("/") != candidate["file_page"].rstrip("/"):
        raise ValueError("Add and review the exact Commons file page as a source before import")
    scene = next((row for row in supplied.get("scenes", []) if row.get("scene_id") == scene_id), None)
    if scene and scene.get("visual_class") == "PUBLIC_DOMAIN_ASSET" and not candidate["licence"].casefold().startswith(("public domain", "pd-", "cc0")):
        raise ValueError("A Creative Commons licensed image cannot fill a public-domain-only scene")
    response = ctx.transport("GET", candidate["image_url"],
                             {"User-Agent": USER_AGENT}, None, 120)
    if response.status >= 400 or not response.body or len(response.body) > MAX_DOWNLOAD_BYTES:
        raise ValueError("Commons image download failed or exceeded 25 MB")
    extension = Path(urlparse(candidate["image_url"]).path).suffix.lower()
    if extension not in (".jpg", ".jpeg", ".png", ".webp"):
        raise ValueError("Unsupported Commons image format")
    temporary = root / f".{candidate_id}{extension}"
    try:
        temporary.write_bytes(response.body)
        status = ManifestBuilder(root).set_shot(scene_id, temporary, source_id, licence_id, licence_text)
    finally:
        temporary.unlink(missing_ok=True)
    credits = root / "source_list.md"
    line = f"- {candidate['title']} — {candidate['artist'] or 'artist unknown'}; {candidate['licence']}; {candidate['file_page']}; licence: {candidate['licence_url'] or 'see file page'}\n"
    with credits.open("a", encoding="utf-8") as output:
        output.write(line)
    candidate["reviewed"] = True
    candidate["watermark_checked"] = True
    write_json(root / "commons_candidates.json", data)
    return {"scene_id": scene_id, "candidate_id": candidate_id, "mapped_scenes": status["mapped_scenes"],
            "credits": str(credits), "publish_ready": False}
