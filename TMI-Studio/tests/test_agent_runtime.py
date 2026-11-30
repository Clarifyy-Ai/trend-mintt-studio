"""A live model must execute only granted, validated local application tools."""

import json

from tmi.http_client import HttpResponse
from tmi.agent_runtime import dispatch
from tmi.studio import Studio


def _unfence(content: str) -> dict:
    """Classic chat fences tool output as untrusted data (SECURITY_AUDIT S1)."""
    assert content.startswith("<untrusted_tool_output>\n") and content.endswith("\n</untrusted_tool_output>")
    return json.loads(content.split("\n", 1)[1].rsplit("\n", 1)[0])


def _approved(studio, amount=0.15):
    row = studio.gate.request_spend(provider="openai", operation="chat", amount_usd=amount)
    studio.gate.grant(row["id"])
    return row["id"]


def test_openai_tool_call_creates_project_then_returns_real_result(tmp_path):
    bodies = []

    def transport(method, url, headers, body, timeout):
        assert method == "POST" and url.endswith("/chat/completions")
        assert headers["Authorization"] == "Bearer fake-key"
        request = json.loads(body)
        bodies.append(request)
        if len(bodies) == 1:
            message = {"role": "assistant", "content": None, "tool_calls": [{
                "id": "call_1", "type": "function", "function": {
                    "name": "create_project", "arguments": json.dumps({
                        "project_id": "bermuda", "topic": "Bermuda Triangle"})}}]}
        else:
            assert request["tool_choice"] == "none"
            assert request["messages"][-1]["role"] == "tool"
            assert _unfence(request["messages"][-1]["content"])["created"] is True
            message = {"role": "assistant", "content": "Created Bermuda project. Research needs review."}
        return HttpResponse(200, {}, json.dumps({"choices": [{"message": message}],
                                                  "usage": {"prompt_tokens": 100,
                                                            "completion_tokens": 20}}).encode())

    studio = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False,
                         environ={"TMI_PROVIDER_MODE": "live", "OPENAI_API_KEY": "fake-key"},
                         transport=transport)
    try:
        agent_id = studio.active_agent()["id"]
        result = studio.chat_now(agent_id, "Create a Bermuda Triangle project",
                                 live_approval=_approved(studio))
        assert "Created Bermuda project" in result["reply"]
        assert (tmp_path / "data" / "episodes" / "bermuda" / "episode.json").is_file()
        assert studio.db.conversation_project(agent_id) == "bermuda"
        assert studio.db.tool_executions(agent_id)[0]["status"] == "done"
        assert len(bodies) == 2
    finally:
        studio.close()


def test_invalid_or_ungranted_tool_cannot_create_project(tmp_path):
    calls = []

    def transport(method, url, headers, body, timeout):
        calls.append(1)
        if len(calls) == 1:
            message = {"role": "assistant", "content": None, "tool_calls": [{
                "id": "call_1", "type": "function", "function": {
                    "name": "create_project", "arguments": json.dumps({
                        "project_id": "../escape", "topic": "Unsafe"})}}]}
        else:
            message = {"role": "assistant", "content": "That project ID is invalid."}
        return HttpResponse(200, {}, json.dumps({"choices": [{"message": message}]}).encode())

    studio = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False,
                         environ={"TMI_PROVIDER_MODE": "live", "OPENAI_API_KEY": "fake-key"},
                         transport=transport)
    try:
        agent_id = studio.active_agent()["id"]
        result = studio.chat_now(agent_id, "Create unsafe project",
                                 live_approval=_approved(studio, amount=0.15))
        assert "invalid" in result["reply"]
        assert not (tmp_path / "escape").exists()
        assert studio.db.tool_executions(agent_id)[0]["status"] == "error"
    finally:
        studio.close()


def test_gemini_function_call_uses_same_local_registry(tmp_path):
    bodies = []

    def transport(method, url, headers, body, timeout):
        assert "generateContent" in url
        request = json.loads(body)
        bodies.append(request)
        if len(bodies) == 1:
            assert any(item["name"] == "create_project"
                       for item in request["tools"][0]["functionDeclarations"])
            part = {"functionCall": {"name": "create_project", "args": {
                "project_id": "gemini_project", "topic": "A science story"}}}
        else:
            assert _unfence(request["contents"][-1]["parts"][0]["functionResponse"]["response"]["result"])["created"]
            part = {"text": "The science project was created."}
        return HttpResponse(200, {}, json.dumps({"candidates": [{"content": {
            "parts": [part]}}]}).encode())

    studio = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False,
                         environ={"TMI_PROVIDER_MODE": "live", "GEMINI_API_KEY": "fake-key"},
                         transport=transport)
    try:
        agent_id = next(item["id"] for item in studio.db.agents() if item["provider"] == "gemini")
        approval = studio.gate.request_spend(provider="gemini", operation="chat", amount_usd=0.15)
        studio.gate.grant(approval["id"])
        result = studio.chat_now(agent_id, "Create a science project", live_approval=approval["id"])
        assert "science project was created" in result["reply"]
        assert (tmp_path / "data" / "episodes" / "gemini_project" / "episode.json").is_file()
        assert len(bodies) == 2
    finally:
        studio.close()


def test_documentary_plan_tool_records_real_blockers_without_paid_call(tmp_path):
    studio = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False)
    try:
        agent = studio.active_agent()
        result = dispatch(studio, agent, "plan_documentary", {
            "project_id": "mystery-1", "topic": "An unsolved mystery",
            "duration_s": 600, "shorts_target": 3,
        })
        assert result["episode_id"] == "mystery-1"
        assert result["stages"][0]["status"] == "complete"
        assert result["stages"][1]["status"] == "blocked"
        assert result["publish_ready"] is False
        assert result["limitations"] == []
        assert studio.db.conversation_project(agent["id"]) == "mystery-1"
        assert (tmp_path / "data" / "episodes" / "mystery-1" / "production_plan.json").is_file()
    finally:
        studio.close()
