import json

import pytest

from tmi.errors import ApprovalRequired, TMIError
from tmi.http_client import HttpResponse
from tmi.paths import project_root
from tmi.pipeline import episode_paths, run_episode, start_live_research
from tmi.studio import Studio
from tmi.util import read_json


def studio(tmp_path, transport, **keys):
    return Studio.open(
        project_root(), data_path=tmp_path, env_file=tmp_path / "missing.env",
        environ={"TMI_PROVIDER_MODE": "live", "TMI_ALLOW_LIVE_RUN": "1", "TMI_BUDGET_USD": "10", **keys},
        use_process_env=False, transport=transport,
    )


def approval(desk, provider="tavily", episode_id="new-topic"):
    row = desk.gate.request_spend(provider=provider, operation="search", amount_usd=1,
                                  episode_id=episode_id, note="one test search")
    desk.gate.grant(row["id"])
    return row["id"]


def test_live_research_requires_matching_grant_without_network(tmp_path):
    calls = []
    desk = studio(tmp_path, lambda *args: calls.append(args), TAVILY_API_KEY="test-key")
    with pytest.raises(ApprovalRequired):
        start_live_research(desk, "new-topic", topic="New topic", approval_id="")
    wrong = approval(desk, episode_id="another-episode")
    with pytest.raises(ApprovalRequired):
        start_live_research(desk, "new-topic", topic="New topic", approval_id=wrong)
    assert calls == []
    assert not episode_paths(tmp_path, "new-topic")["research"].exists()
    desk.close()


def test_live_research_saves_only_unverified_url_candidates(tmp_path):
    calls = []

    def transport(*args):
        calls.append(args)
        payload = {"results": [
            {"title": "Document", "url": "https://example.org/document", "content": "Search snippet"},
            {"title": "Duplicate", "url": "https://example.org/document", "content": "Other"},
            {"title": "Invalid", "url": "javascript:alert(1)", "content": "Ignore"},
        ]}
        return HttpResponse(200, {}, json.dumps(payload).encode())

    desk = studio(tmp_path, transport, TAVILY_API_KEY="test-key")
    grant = approval(desk)
    result = start_live_research(desk, "new-topic", topic="New topic", approval_id=grant)
    saved = read_json(episode_paths(tmp_path, "new-topic")["research"])
    record = read_json(episode_paths(tmp_path, "new-topic")["episode"])
    assert len(calls) == 1
    assert result["status"] == "needs_review"
    assert result["candidate_count"] == 1
    assert saved["results"][0]["evidence_label"] == "Unverified"
    assert saved["results"][0]["source_reviewed"] is False
    assert saved["results"][0]["licence_reviewed"] is False
    assert record["stages"]["research"]["status"] == "needs_review"
    assert record["publish_ready"] is False
    with pytest.raises(TMIError):
        run_episode(desk, "new-topic", topic="New topic", mode="mock")
    assert read_json(episode_paths(tmp_path, "new-topic")["research"]) == saved
    with pytest.raises(TMIError):
        start_live_research(desk, "new-topic", topic="New topic", approval_id=approval(desk))
    assert len(calls) == 1
    desk.close()


def test_serper_results_are_normalized_without_claims(tmp_path):
    def transport(*args):
        return HttpResponse(200, {}, json.dumps({"organic": [{"title": "Article", "link": "https://example.com/a", "snippet": "One line"}]}).encode())

    desk = studio(tmp_path, transport, SERPER_API_KEY="test-key")
    result = start_live_research(desk, "new-topic", topic="New topic", approval_id=approval(desk, "serper"), provider="serper")
    saved = read_json(episode_paths(tmp_path, "new-topic")["research"])
    assert result["candidate_count"] == 1
    assert saved["candidate_only"] is True
    assert saved["results"][0]["url"] == "https://example.com/a"
    assert not episode_paths(tmp_path, "new-topic")["script"].exists()
    desk.close()
