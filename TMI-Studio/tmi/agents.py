"""Owner-created agents. Mock replies are labeled. Live replies need a granted spend approval."""

from __future__ import annotations

import json

from tmi.catalog import PROVIDERS
from tmi.errors import ApprovalRequired, NotFound, TMIError

DEFAULTS = (
    {
        "name": "Producer",
        "provider": "openai",
        "model": PROVIDERS["openai_chat"]["model"],
        "context_label": "pipeline",
        "system_prompt": (
            "You are the producer for Trend Mintt Studio, a local Telugu documentary desk. "
            "Never invent sources, dates, measurements, quotes, or licences. "
            "If a fact was not retrieved in this run, say it is unverified. "
            "A film is usually 10–12 minutes, 16:9. Use the project's approved Short count (0–12); "
            "legacy projects without a count expect 5–6 standalone vertical stories. "
            "Paid API calls happen only after the owner grants a spend approval inside the budget. "
            "Follow the bundled owner protocol and master system; use standard spoken Telugu."
        ),
    },
    {
        "name": "Research",
        "provider": "gemini",
        "model": PROVIDERS["gemini_chat"]["model"],
        "context_label": "research",
        "system_prompt": (
            "You collect sources for a Telugu documentary. Return only items the search tools returned. "
            "Do not add URLs from memory. Say when the result list is empty."
        ),
    },
    {
        "name": "Telugu script",
        "provider": "openai",
        "model": PROVIDERS["openai_chat"]["model"],
        "context_label": "script",
        "system_prompt": (
            "You draft Telugu narration. Mark every sentence unverified unless a source id from this run supports it. "
            "Do not invent citations."
        ),
    },
    {
        "name": "Picture",
        "provider": "gemini",
        "model": PROVIDERS["gemini_chat"]["model"],
        "context_label": "visuals",
        "system_prompt": (
            "You plan shots. Generated images are illustrations, not photographs of the place. "
            "Commons files need the licence copied from the file page."
        ),
    },
    {
        "name": "QC",
        "provider": "gemini",
        "model": PROVIDERS["gemini_chat"]["model"],
        "context_label": "qc",
        "system_prompt": (
            "You check duration, frame size, Telugu text, licences, and whether publish_ready must stay false. "
            "Do not wave through a mock package."
        ),
    },
)


def seed_agents(db) -> None:
    if db.agents():
        return
    for item in DEFAULTS:
        db.add_agent(**item, enabled_tools="status,jobs,estimate,produce,create,review,resume")


TOOL_NAMES = frozenset({"status", "jobs", "estimate", "produce", "approve", "review", "resume", "create",
                        "browser", "terminal", "code", "mcp", "desktop",
                        "list_projects", "create_project", "inspect_project", "get_job_status",
                        "inspect_media", "estimate_production_cost", "edit_attached_video",
                        "advance_documentary"})


def _tools(value) -> str:
    names = set(value.split(",") if isinstance(value, str) else value)
    names = {name.strip() for name in names if name.strip()}
    if not names <= TOOL_NAMES:
        raise TMIError("Unknown agent tool permission")
    return ",".join(sorted(names))


# anthropic / xai / openrouter run Auto chat through tmi.llm behind the spend gate (tmi.llm.gateway)
AGENT_PROVIDERS = ("openai", "gemini", "ollama", "anthropic", "xai", "openrouter")


def create_agent(db, *, name: str, provider: str, model: str, context_label: str, system_prompt: str,
                 memory: str = "", enabled_tools="status,jobs,estimate,produce") -> dict:
    if provider not in AGENT_PROVIDERS:
        raise TMIError("provider must be one of " + ", ".join(AGENT_PROVIDERS))
    if not name.strip() or not system_prompt.strip() or not context_label.strip():
        raise TMIError("name, context, and system prompt are required")
    if not model.strip():
        from tmi.llm.gateway import DEFAULT_MODELS
        model = DEFAULT_MODELS.get(provider) or PROVIDERS[provider + "_chat"]["model"]
    return db.add_agent(
        name=name.strip(),
        provider=provider,
        model=model.strip(),
        context_label=context_label.strip(),
        system_prompt=system_prompt.strip(),
        memory=memory.strip(),
        enabled_tools=_tools(enabled_tools),
    )


def update_agent(db, agent_id: str, *, name=None, provider=None, model=None, context_label=None,
                 system_prompt=None, memory=None, enabled_tools=None) -> dict:
    current = db.get_agent(agent_id)
    if not current:
        raise NotFound(f"No agent {agent_id}")
    changes = {key: value.strip() for key, value in {
        "name": name, "provider": provider, "model": model, "context_label": context_label,
        "system_prompt": system_prompt, "memory": memory,
    }.items() if value is not None}
    if "provider" in changes and changes["provider"] not in AGENT_PROVIDERS:
        raise TMIError("provider must be one of " + ", ".join(AGENT_PROVIDERS))
    for key in ("name", "model", "context_label", "system_prompt"):
        if key in changes and not changes[key]:
            raise TMIError(f"{key} cannot be empty")
    if enabled_tools is not None:
        changes["enabled_tools"] = _tools(enabled_tools)
    return db.update_agent(agent_id, changes)


def delete_agent(db, agent_id: str) -> None:
    if not db.get_agent(agent_id):
        raise NotFound(f"No agent {agent_id}")
    db.delete_agent(agent_id)


def _local_command(ctx, jobs, agent: dict, text: str) -> str | None:
    if not text.startswith("/"):
        return None
    command, _, argument = text[1:].partition(" ")
    command = command.lower()
    if command == "help":
        return (
            "Commands: /create EP | TOPIC, /produce EP | TOPIC, /resume EP, /review EP, "
            "/status EP, /jobs, /estimate TOPIC, /approve EP STAGE. "
            "For a video attached in chat, say: 'Make this video 30 seconds', "
            "'Trim first 15 seconds', 'Remove between 30 and 45 seconds', "
            "'Resize to 720p', 'Change video speed to 1.5x', or 'Extract audio'."
        )
    if command not in TOOL_NAMES:
        return "Unknown command. Type /help."
    if command not in set(agent.get("enabled_tools", "").split(",")):
        return f"This agent is not allowed to use /{command}."
    if command == "jobs":
        return json.dumps([{"id": row["id"], "kind": row["kind"], "status": row["status"]}
                           for row in ctx.db.jobs(10)], ensure_ascii=False)
    if command == "estimate":
        if not argument.strip():
            return "Usage: /estimate TOPIC"
        return (f"Provisional ceiling for {argument.strip()}: ₹{ctx.settings.budget_inr:.0f}. "
                "No provider price was verified and no spend started.")
    if command in ("status", "review"):
        if not argument.strip():
            return f"Usage: /{command} EPISODE_ID"
        from tmi.pipeline import load_episode
        try:
            record = load_episode(ctx, argument.strip())
        except NotFound:
            return "Episode not found."
        result = {"id": record["id"], "topic": record["topic"],
                  "stages": record.get("stages", {}),
                  "publish_ready": record.get("publish_ready", False)}
        if command == "review":
            result["pending_stages"] = [name for name, info in record.get("stages", {}).items()
                                        if info.get("status") in ("WAITING_FOR_APPROVAL", "pending")]
            result["approvals"] = [{"stage": row["stage"], "status": row["status"]}
                                   for row in ctx.db.approvals(episode_id=argument.strip())[:20]
                                   if row["kind"] == "content"]
        return json.dumps(result, ensure_ascii=False)
    if command == "create":
        episode_id, separator, topic = argument.partition("|")
        episode_id, topic = episode_id.strip(), topic.strip()
        if not separator or not episode_id or not topic:
            return "Usage: /create EPISODE_ID | TOPIC"
        from tmi.pipeline import create_episode, episode_paths
        if episode_paths(ctx.settings.data_dir, episode_id)["episode"].exists():
            return "Episode already exists. Use /review or /resume."
        record = create_episode(ctx, episode_id, topic)
        record["producer_agent_id"] = agent["id"]
        from tmi.util import write_json
        write_json(episode_paths(ctx.settings.data_dir, episode_id)["episode"], record)
        return f"Created {episode_id} for {topic}. Add reviewed sources before production."
    if command in ("produce", "resume"):
        episode_id, separator, topic = argument.partition("|")
        episode_id = episode_id.strip()
        topic = topic.strip() if separator else ""
        if not episode_id:
            return f"Usage: /{command} EPISODE_ID" + (" | TOPIC" if command == "produce" else "")
        if not topic:
            from tmi.pipeline import load_episode
            try:
                topic = load_episode(ctx, episode_id)["topic"]
            except NotFound:
                if episode_id == "jagannath-temple":
                    topic = "Jagannath Temple, Puri"
                else:
                    return "Provide a topic: /produce EPISODE_ID | TOPIC"
        job_id = jobs.enqueue("episode", {"episode_id": episode_id, "topic": topic,
                                          "approve_visuals": False, "mode": "mock", "agent_id": agent["id"]}, lane="production")
        return f"Queued production job {job_id} for {episode_id} with agent {agent['name']}. Check /jobs for progress."
    if command == "approve":
        parts = argument.split()
        if len(parts) != 2:
            return "Usage: /approve EPISODE_ID STAGE"
        episode_id, stage = parts
        if stage not in {"research", "script", "factcheck", "scenes", "visuals", "assets", "voice", "render", "qc", "voice_sample", "generation", "final_video"}:
            return "Unknown approval stage. Use research, script, factcheck, scenes, assets, voice, render, or qc."
        from tmi.pipeline import load_episode
        try:
            load_episode(ctx, episode_id)
        except NotFound:
            return "Episode not found."
        row = ctx.gate.grant_content(episode_id, stage, f"Owner chat command through agent {agent['id']}.")
        return f"Granted content approval {row['id']} for {episode_id}/{stage}. No API call started."
    return None


def handle_chat(ctx, jobs, *, agent_id: str, text: str, live_approval: str = "") -> dict:
    agent = ctx.db.get_agent(agent_id)
    if not agent:
        raise NotFound(f"No agent {agent_id}")
    ctx.db.add_message(agent_id, "user", text, mock=False)
    stripped = text.strip()
    edit_text = stripped[6:].strip() if stripped.lower().startswith("/edit ") else stripped
    if not stripped.startswith("/") or stripped.lower().startswith("/edit "):
        from tmi.chat_edit import parse_edit_intent, queue_chat_edit

        intent = parse_edit_intent(edit_text)
        if intent is not None:
            queued = None
            try:
                queued = queue_chat_edit(ctx, jobs, agent_id, intent)
                reply = (f"Queued real {queued['operation']} edit job {queued['job_id']} for video project "
                         f"{queued['project_id']}. Your original is preserved. Check Background jobs for the output.")
            except Exception as exc:
                reply = str(exc)
            ctx.db.add_message(agent_id, "assistant", reply, mock=False)
            return {"reply": reply, "mock": False, "agent_id": agent_id,
                    "job_id": queued["job_id"] if queued else None}
    reply = _local_command(ctx, jobs, agent, stripped)
    if reply is not None:
        ctx.db.add_message(agent_id, "assistant", reply, mock=True)
        return {"reply": reply, "mock": True, "agent_id": agent_id}
    if live_approval:
        reply = _live_reply(ctx, agent, text, live_approval)
        ctx.db.add_message(agent_id, "assistant", reply, mock=False)
        return {"reply": reply, "mock": False, "agent_id": agent_id}
    reply = (
        f"[mock · {agent['provider']} · {agent['model']}] "
        "ఇది నమూనా సమాధానం కాదు. మూలాలు తీసుకోలేదు. "
        "This is not a model response, and no sources were retrieved. "
        f"Context: {agent['context_label']}."
    )
    ctx.db.add_message(agent_id, "assistant", reply, mock=True)
    return {"reply": reply, "mock": True, "agent_id": agent_id}


def _live_reply(ctx, agent: dict, text: str, approval_id: str) -> str:
    from tmi.agent_runtime import run_live_agent

    return run_live_agent(ctx, agent, text, approval_id)
