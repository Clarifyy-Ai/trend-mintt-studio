import io
import json

import pytest
from PIL import Image

from tmi.commons_assets import discover_commons, import_commons_candidate
from tmi.http_client import HttpResponse
from tmi.pipeline import create_episode, episode_paths
from tmi.studio import Studio
from tmi.util import read_json, write_json


def setup(tmp_path):
    calls = []
    picture = io.BytesIO()
    Image.new("RGB", (32, 24), "green").save(picture, format="JPEG")
    response = {"query": {"pages": [{"title": "File:Temple.jpg", "imageinfo": [{
        "mime": "image/jpeg", "thumburl": "https://upload.wikimedia.org/test/Temple.jpg",
        "descriptionurl": "https://commons.wikimedia.org/wiki/File:Temple.jpg",
        "extmetadata": {"LicenseShortName": {"value": "CC BY-SA 4.0"},
                        "LicenseUrl": {"value": "https://creativecommons.org/licenses/by-sa/4.0/"},
                        "Artist": {"value": "<b>Test Artist</b>"},
                        "Credit": {"value": "Museum"}},
    }]}]}}

    def transport(method, url, headers, body, timeout):
        calls.append(url)
        if "api.php" in url:
            return HttpResponse(200, {}, json.dumps(response).encode())
        return HttpResponse(200, {"content-type": "image/jpeg"}, picture.getvalue())

    desk = Studio.open(data_path=tmp_path, env_file=tmp_path / "none.env", use_process_env=False,
                       transport=transport)
    create_episode(desk, "temple", "Temple history")
    root = episode_paths(tmp_path, "temple")["root"]
    write_json(root / "owner_input.json", {
        "sources": [{"source_id": "commons-source", "url": "https://commons.wikimedia.org/wiki/File:Temple.jpg", "reviewed": True}],
        "licence_ids": ["cc-by-sa-4"],
        "scenes": [{"scene_id": "s001", "visual_class": "LICENSED_STOCK_MEDIA", "duration_s": 6}],
    })
    return desk, root, calls


def test_discovery_stores_unreviewed_attributed_candidates(tmp_path):
    desk, root, calls = setup(tmp_path)
    try:
        result = discover_commons(desk, "temple", scene_id="s001", query="temple", limit=3)
        row = read_json(root / "commons_candidates.json")["s001"]["candidates"][0]
        assert result["candidate_count"] == 1
        assert row["licence"] == "CC BY-SA 4.0"
        assert row["artist"] == "Test Artist"
        assert row["reviewed"] is False and row["watermark_checked"] is False
        assert len(calls) == 1 and "gsrnamespace=6" in calls[0]
    finally:
        desk.close()


def test_import_requires_explicit_review_and_maps_licensed_image(tmp_path):
    desk, root, calls = setup(tmp_path)
    try:
        discover_commons(desk, "temple", scene_id="s001", query="temple")
        row = read_json(root / "commons_candidates.json")["s001"]["candidates"][0]
        with pytest.raises(ValueError, match="Review the file page"):
            import_commons_candidate(desk, "temple", scene_id="s001", candidate_id=row["candidate_id"],
                                     source_id="commons-source", licence_id="cc-by-sa-4",
                                     licence_text="CC BY-SA 4.0", file_page_reviewed=False,
                                     watermark_checked=True)
        assert len(calls) == 1
        result = import_commons_candidate(desk, "temple", scene_id="s001", candidate_id=row["candidate_id"],
                                          source_id="commons-source", licence_id="cc-by-sa-4",
                                          licence_text="CC BY-SA 4.0", file_page_reviewed=True,
                                          watermark_checked=True)
        assert result["mapped_scenes"] == 1 and result["publish_ready"] is False
        assert "Test Artist" in (root / "source_list.md").read_text(encoding="utf-8")
        assert len(calls) == 2
    finally:
        desk.close()


def test_bad_or_missing_licence_is_not_imported(tmp_path):
    desk, root, calls = setup(tmp_path)
    try:
        discover_commons(desk, "temple", scene_id="s001", query="temple")
        data = read_json(root / "commons_candidates.json")
        row = data["s001"]["candidates"][0]
        row["reusable_label"] = False
        write_json(root / "commons_candidates.json", data)
        with pytest.raises(ValueError, match="CC/PD"):
            import_commons_candidate(desk, "temple", scene_id="s001", candidate_id=row["candidate_id"],
                                     source_id="commons-source", licence_id="cc-by-sa-4",
                                     licence_text="CC BY-SA 4.0", file_page_reviewed=True,
                                     watermark_checked=True)
        assert len(calls) == 1
    finally:
        desk.close()
