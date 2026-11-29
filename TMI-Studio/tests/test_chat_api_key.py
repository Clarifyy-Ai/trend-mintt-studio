"""The agent asks for a missing key in chat; the value is saved to the vault (not .env) and never reaches the transcript."""

import json

import pytest

from tmi import auto_agent
from test_auto_agent import Fake, _call, _say, make  # noqa: F401  (fixture reuse)

NEW = "tvly-brand-new-secret-998877"


def test_key_card_saves_to_vault_and_hides_value(make):  # noqa: F811
    studio, fake, agent, conv, chat = make([_call("request_api_key", {"key_name": "tavily", "reason": "web search"}),
                                            _say("Thanks, search is ready.")])
    run = auto_agent.start_run(studio, agent, conv, "set up search", chat)
    v = auto_agent.advance(studio, run["id"])
    assert v["status"] == "awaiting_approval" and v["pending"]["kind"] == "secret"
    assert v["pending"]["key_name"] == "TAVILY_API_KEY" and "action" not in v["pending"]
    with pytest.raises(ValueError):
        auto_agent.resolve(studio, run["id"], "approve", "   ")
    auto_agent.resolve(studio, run["id"], "approve", NEW)
    v = auto_agent.advance(studio, run["id"])
    assert v["status"] == "done"
    assert studio.settings.key_set("TAVILY_API_KEY")
    assert studio.settings.vault.get("TAVILY_API_KEY") == NEW
    env = studio.settings.env_file
    assert not env.exists() or NEW not in env.read_text(encoding="utf-8")
    assert NEW not in json.dumps(v) and all(NEW not in b for b in fake.chat_bodies)
    assert "saved locally" in fake.last_tool_content()


def test_skip_and_unknown_key(make):  # noqa: F811
    studio, fake, agent, conv, chat = make([_call("request_api_key", {"key_name": "NOPE"}),
                                            _call("request_api_key", {"key_name": "ELEVENLABS_API_KEY"}, "c2"),
                                            _say("Okay.")])
    run = auto_agent.start_run(studio, agent, conv, "voice", chat)
    v = auto_agent.advance(studio, run["id"])
    assert v["pending"], (v["status"], v["error"], v["final"], v["steps"])
    assert v["pending"]["key_name"] == "ELEVENLABS_API_KEY"
    auto_agent.resolve(studio, run["id"], "deny")
    v = auto_agent.advance(studio, run["id"])
    assert v["status"] == "done" and not studio.settings.key_set("ELEVENLABS_API_KEY")
    assert "skipped" in fake.last_tool_content()
