"""Command line for Trend Mintt Studio."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from getpass import getpass
from pathlib import Path

from tmi import __version__
from tmi.catalog import PROVIDERS, VERIFIED_ON
from tmi.config import KEY_NAMES, load_settings, save_settings_values, write_env_file
from tmi.errors import NotFound
from tmi.paths import font_regular, project_root
from tmi.pipeline import add_owner_source, create_episode, episode_paths, import_file, load_episode, run_episode, start_live_research
from tmi.redact import mask
from tmi.studio import Studio
from tmi.youtube import REQUIRED_PRIVACY, start_resumable_upload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tmi", description="Trend Mintt Studio local documentary desk")
    parser.add_argument("--version", action="version", version=f"tmi {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("gui", help="Open the desktop window")
    web = sub.add_parser("web", help="Open the web UI in a desktop window (127.0.0.1 only)")
    web.add_argument("--browser", action="store_true")
    web.add_argument("--port", type=int, default=0)
    sub.add_parser("doctor", help="Check Python, FFmpeg, and the Telugu font")
    sub.add_parser("providers", help="Show verified endpoints and model ids")
    data_cmd = sub.add_parser("data", help="Runtime data folder tools")
    data_sub = data_cmd.add_subparsers(dest="data_cmd", required=True)
    data_migrate = data_sub.add_parser("migrate", help="Copy legacy ./data to the per-user data dir (never deletes)")
    data_migrate.add_argument("--yes", action="store_true", help="Actually copy; without it only shows the plan")
    sub.add_parser("list", help="List local episodes")
    project = sub.add_parser("project", help="Manage local episode projects without deleting originals")
    project_sub = project.add_subparsers(dest="project_cmd", required=True)
    project_duplicate = project_sub.add_parser("duplicate", help="Copy inputs into a new draft project")
    project_duplicate.add_argument("episode_id")
    project_duplicate.add_argument("new_id")
    project_archive = project_sub.add_parser("archive", help="Hide a project without moving its files")
    project_archive.add_argument("episode_id")
    project_restore = project_sub.add_parser("restore", help="Restore an archived project")
    project_restore.add_argument("episode_id")
    project_export = project_sub.add_parser("export", help="Write a credential-free project ZIP")
    project_export.add_argument("episode_id")
    project_export.add_argument("--out", required=True, type=Path)

    estimate = sub.add_parser("estimate", help="Show a provisional episode estimate; never spends")
    estimate.add_argument("topic", nargs="?", default="")
    estimate.add_argument("--format", choices=("long", "shorts", "both"), default="both")
    estimate.add_argument("--duration", type=int, default=10, help="Target long-form minutes")

    status = sub.add_parser("status", help="Show an episode stage board")
    status.add_argument("episode_id")
    resume = sub.add_parser("resume", help="Resume a mock episode from persisted files")
    resume.add_argument("episode_id")
    resume.add_argument("--approve-visuals", action="store_true")
    report = sub.add_parser("report", help="Show existing QC and package paths")
    report.add_argument("episode_id")
    approve = sub.add_parser("approve", help="Grant a content-stage approval")
    approve.add_argument("episode_id")
    approve.add_argument("stage")
    reject = sub.add_parser("reject", help="Record rejection of a content stage")
    reject.add_argument("episode_id")
    reject.add_argument("stage")
    reject.add_argument("--reason", required=True)

    configure = sub.add_parser("configure", help="Write .env without printing secrets")
    configure.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    configure.add_argument("--non-interactive", action="store_true")

    agents = sub.add_parser("agents", help="List or create chat agents")
    agents_sub = agents.add_subparsers(dest="agents_cmd", required=True)
    agents_sub.add_parser("list")
    create = agents_sub.add_parser("create")
    create.add_argument("--name", required=True)
    create.add_argument("--provider", required=True, choices=("openai", "gemini"))
    create.add_argument("--model", default="")
    create.add_argument("--context", required=True)
    create.add_argument("--prompt", required=True)

    chat = sub.add_parser("chat", help="Send one message. /produce queues work and returns.")
    chat.add_argument("--agent", required=True, help="Agent id or name")
    chat.add_argument("--message", required=True)
    chat.add_argument("--live-approval", default="", help="Granted spend approval id. Omit to stay on the mock reply.")

    episode = sub.add_parser("episode", help="Create or run an episode")
    ep_sub = episode.add_subparsers(dest="episode_cmd", required=True)
    ep_create = ep_sub.add_parser("create")
    ep_create.add_argument("--id", required=True)
    ep_create.add_argument("--topic", required=True)
    ep_research_request = ep_sub.add_parser("research-request", help="Request one paid source search; makes no network call")
    ep_research_request.add_argument("episode_id")
    ep_research_request.add_argument("--topic", required=True)
    ep_research_request.add_argument("--provider", choices=("tavily", "serper"), default="tavily")
    ep_research_live = ep_sub.add_parser("research-live", help="Run one approved search, then stop for source review")
    ep_research_live.add_argument("episode_id")
    ep_research_live.add_argument("--topic", required=True)
    ep_research_live.add_argument("--provider", choices=("tavily", "serper"), default="tavily")
    ep_research_live.add_argument("--approval", required=True, help="Granted spend approval id from the Approvals page")
    ep_sources = ep_sub.add_parser("sources-template", help="Create an unreviewed source template from search leads")
    ep_sources.add_argument("episode_id")
    ep_sources_approve = ep_sub.add_parser("sources-approve", help="Validate and record approval of current source and claim bundle")
    ep_sources_approve.add_argument("episode_id")
    ep_script_request = ep_sub.add_parser("script-request", help="Request one capped paid Telugu script draft; no network call")
    ep_script_request.add_argument("episode_id")
    ep_script_request.add_argument("--provider", choices=("openai", "gemini"), default="openai")
    ep_script_live = ep_sub.add_parser("script-live", help="Run one approved script draft from reviewed sources")
    ep_script_live.add_argument("episode_id")
    ep_script_live.add_argument("--provider", choices=("openai", "gemini"), default="openai")
    ep_script_live.add_argument("--approval", required=True)
    ep_voice_approve = ep_sub.add_parser("voice-script-approve", help="Approve the current spoken Telugu script for narration")
    ep_voice_approve.add_argument("episode_id")
    ep_script_promote = ep_sub.add_parser("script-draft-promote", help="Promote an editorially reviewed script draft for narration")
    ep_script_promote.add_argument("episode_id")
    ep_voice_request = ep_sub.add_parser("voice-request", help="Request a cost-capped Bharadwaj narration; no API call")
    ep_voice_request.add_argument("episode_id")
    ep_voice_live = ep_sub.add_parser("voice-live", help="Generate one approved ElevenLabs narration draft")
    ep_voice_live.add_argument("episode_id")
    ep_voice_live.add_argument("--approval", required=True)
    ep_run = ep_sub.add_parser("run")
    ep_run.add_argument("episode_id")
    ep_run.add_argument("--topic", default="Jagannath Temple, Puri")
    ep_run.add_argument("--mode", default="mock", choices=("mock", "live"))
    ep_run.add_argument("--approve-visuals", action="store_true")
    ep_run.add_argument("--background", action="store_true")
    ep_run.add_argument("--dry-run", action="store_true", help="Print the plan; make no files or calls")
    ep_run.add_argument("--format", choices=("long", "shorts", "both"), default="both")
    ep_run.add_argument("--duration", type=int, default=10, help="Requested minutes; mock fixture remains fixed")
    ep_run.add_argument("--until", choices=("research", "script", "scenes", "complete"), default="complete")
    ep_run.add_argument("--auto", action="store_true", help="Use pre-existing gates only; never publishes")
    ep_status = ep_sub.add_parser("status")
    ep_status.add_argument("episode_id")
    ep_ok = ep_sub.add_parser("approve")
    ep_ok.add_argument("episode_id")
    ep_ok.add_argument("--stage", default="visuals")

    jobs = sub.add_parser("jobs", help="Show the job queue")
    jobs_sub = jobs.add_subparsers(dest="jobs_cmd", required=True)
    jobs_sub.add_parser("list")

    costs = sub.add_parser("costs", help="Show the cost ledger")
    costs.add_argument("--episode", default="")

    imp = sub.add_parser("import", help="Copy a local file into an episode with a licence note")
    imp.add_argument("episode_id")
    imp.add_argument("--kind", required=True)
    imp.add_argument("--file", required=True)
    imp.add_argument("--licence", required=True)
    imp.add_argument("--source", required=True)

    source = sub.add_parser("source", help="Record a source the owner attests. Software does not verify it.")
    source_sub = source.add_subparsers(dest="source_cmd", required=True)
    source_add = source_sub.add_parser("add")
    source_add.add_argument("episode_id")
    source_add.add_argument("--title", required=True)
    source_add.add_argument("--url", required=True)
    source_add.add_argument("--licence", required=True)
    source_add.add_argument("--note", required=True)

    yt = sub.add_parser("youtube-upload", help="Private YouTube upload. Refuses any other privacy.")
    yt.add_argument("episode_id")
    yt.add_argument("--privacy", required=True)
    yt.add_argument("--approval", required=True, help="Granted spend approval id")
    yt.add_argument("--file", default="")

    private = sub.add_parser("upload-private", help="Alias for the separate private-only YouTube command")
    private.add_argument("episode_id")
    private.add_argument("--approval", required=True, help="Granted spend approval id")
    private.add_argument("--file", default="")

    accept = sub.add_parser("acceptance", help="Run the 20 package checks and write the QC report")
    accept.add_argument("episode_id")

    args = parser.parse_args(argv)
    try:
        return _dispatch(args)
    except Exception as exc:
        print(redact_cli(str(exc)), file=sys.stderr)
        return 1


def redact_cli(message: str) -> str:
    try:
        studio = Studio.open(start_workers=False)
        text = studio.log(message)
        studio.close()
        return text
    except Exception:
        return message


def _dispatch(args) -> int:
    if args.command == "gui":
        from tmi.gui import launch

        launch()
        return 0
    if args.command == "web":
        from tmi.webapp import main as web_main

        return web_main((["--browser"] if args.browser else []) + (["--port", str(args.port)] if args.port else []))
    if args.command == "doctor":
        return doctor()
    if args.command == "providers":
        return show_providers()
    if args.command == "data":
        from tmi.data_migration import MigrationError, migrate
        from tmi.paths import data_dir, legacy_data_dir
        try:
            result = migrate(legacy_data_dir(), data_dir(), approved=args.yes)
        except MigrationError as exc:
            print(f"Migration refused: {exc}")
            return 1
        print(f"{result['source']} -> {result['destination']}: {result['file_count']} files, "
              f"{result['total_bytes']} bytes; status={result['status']}, copied={result['copied']}")
        if not args.yes:
            print("Nothing copied. Re-run with --yes to copy. The old folder is never deleted.")
        return 0
    if args.command == "configure":
        return configure(args)
    studio = Studio.open(start_workers=False)
    try:
        if args.command == "agents":
            return agents_cmd(studio, args)
        if args.command == "chat":
            return chat_cmd(studio, args)
        if args.command == "episode":
            return episode_cmd(studio, args)
        if args.command == "project":
            return project_cmd(studio, args)
        if args.command == "list":
            return list_episodes(studio)
        if args.command == "estimate":
            return estimate_cmd(studio, args)
        if args.command == "status":
            return status_cmd(studio, args.episode_id)
        if args.command == "resume":
            record = load_episode(studio, args.episode_id)
            result = run_episode(studio, args.episode_id, topic=record["topic"], approve_visuals=args.approve_visuals, mode="mock")
            print(result["status"])
            return 0 if result["status"] in ("done", "needs_approval") else 2
        if args.command == "report":
            return report_cmd(studio, args.episode_id)
        if args.command in ("approve", "reject"):
            status = "granted" if args.command == "approve" else "denied"
            note = "Granted from CLI." if status == "granted" else args.reason
            row = studio.db.request_approval(kind="content", episode_id=args.episode_id, stage=args.stage, amount_usd=0, note=note, status=status)
            print(f"{status} {row['id']} {args.episode_id}:{args.stage}")
            return 0
        if args.command == "jobs":
            for job in studio.db.jobs():
                print(f"{job['id']} {job['lane']} {job['kind']} {job['status']}")
            return 0
        if args.command == "costs":
            rows = studio.db.ledger(args.episode or None)
            total = 0.0
            for row in rows:
                amount = float(row["actual_usd"] or 0)
                total += amount
                print(f"{row['ts']} {row['provider']} {row['operation']} ${amount:.4f} mock={bool(row['mock'])} {row['note']}")
            print(f"total_usd={total:.4f} budget_usd={studio.settings.budget_usd:.2f} mode={studio.settings.provider_mode}")
            return 0
        if args.command == "import":
            item = import_file(
                studio,
                args.episode_id,
                kind=args.kind,
                file=Path(args.file),
                licence=args.licence,
                source=args.source,
            )
            print(json.dumps({k: item[k] for k in ("kind", "licence", "provider")}, ensure_ascii=False))
            return 0
        if args.command == "source":
            item = add_owner_source(
                studio,
                args.episode_id,
                title=args.title,
                url=args.url,
                licence=args.licence,
                note=args.note,
            )
            print("Recorded an owner-attested source. independently_verified_by_software=false")
            print(item["title"])
            return 0
        if args.command in ("youtube-upload", "upload-private"):
            if args.command == "upload-private":
                args.privacy = REQUIRED_PRIVACY
            return youtube_cmd(studio, args)
        if args.command == "acceptance":
            from tmi.acceptance import persist_qc

            report = persist_qc(studio, args.episode_id)
            print(f"{report['passed']}/{report['total']} passed. publish_ready={report['publish_ready']}")
            for item in report["checks"]:
                mark = "PASS" if item["passed"] else "FAIL"
                print(f"{item['id']} {mark} {item['name']} — {item['detail']}")
            return 0 if report["passed"] == report["total"] else 2
    finally:
        studio.close()
    return 1


def doctor() -> int:
    print(f"python {sys.version.split()[0]}")
    print(f"tmi {__version__}")
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    print(f"ffmpeg {ffmpeg or 'MISSING'}")
    print(f"ffprobe {ffprobe or 'MISSING'}")
    font = font_regular()
    print(f"telugu_font {'ok' if font.is_file() else 'MISSING'} {font}")
    settings = load_settings()
    view = settings.public_view()
    print(f"mode {view['provider_mode']} budget_usd {view['budget_usd']}")
    for name, present in view["keys_present"].items():
        print(f"{name} {'set' if present else 'empty'}")
    from tmi.readiness import readiness

    report = readiness(settings)
    for name, passed in report["checks"].items():
        print(f"{name} {'ok' if passed else 'MISSING'}")
    print(f"local_publish_render_ready {report['local_publish_render_ready']}")
    print(f"automatic_episode_ready {report['automatic_episode_ready']}")
    print(report["note"])
    return 0 if ffmpeg and ffprobe and font.is_file() else 1


def list_episodes(studio: Studio) -> int:
    root = studio.settings.data_dir / "episodes"
    if not root.is_dir():
        print("No episodes.")
        return 0
    count = 0
    for path in sorted(root.iterdir()):
        record = __import__("tmi.util", fromlist=["read_json"]).read_json(path / "episode.json")
        if record:
            print(f"{record['id']}\t{record.get('topic', '')}\t{record.get('provider_mode', 'mock')}")
            count += 1
    if not count:
        print("No episodes.")
    return 0


def project_cmd(studio: Studio, args) -> int:
    from tmi.project_management import duplicate_episode, export_episode, set_episode_archived

    if args.project_cmd == "duplicate":
        result = duplicate_episode(studio, args.episode_id, args.new_id)
    elif args.project_cmd == "archive":
        result = set_episode_archived(studio, args.episode_id, True)
    elif args.project_cmd == "restore":
        result = set_episode_archived(studio, args.episode_id, False)
    else:
        result = export_episode(studio, args.episode_id, args.out)
    print(json.dumps(result, ensure_ascii=False))
    return 0


def estimate_cmd(studio: Studio, args) -> int:
    minutes = max(1, min(30, args.duration))
    # Conservative planning allowances, not vendor quotes.
    categories = {"research_llm": 450, "tts": 650, "images": 1400, "video": 1800, "music_sfx": 350}
    if args.format == "shorts":
        categories = {"research_llm": 250, "tts": 250, "images": 600, "video": 900, "music_sfx": 150}
    scale = minutes / 10 if args.format != "shorts" else 1
    rows = {name: round(value * scale, 2) for name, value in categories.items()}
    total = round(sum(rows.values()), 2)
    print(json.dumps({"currency": "INR", "provisional": True, "topic": args.topic, "format": args.format, "minutes": minutes, "categories": rows, "total_inr": total, "ceiling_inr": studio.settings.budget_inr, "spend_started": False}, ensure_ascii=False, indent=2))
    return 0 if total <= studio.settings.budget_inr else 2


def status_cmd(studio: Studio, episode_id: str) -> int:
    record = load_episode(studio, episode_id)
    print(f"{record['id']} — {record['topic']}")
    for name, info in (record.get("stages") or {}).items():
        print(f"{name:14} {info.get('status', 'NOT_STARTED'):22} {info.get('detail', '')}")
    if not record.get("stages"):
        print("No stages recorded.")
    return 0


def report_cmd(studio: Studio, episode_id: str) -> int:
    paths = episode_paths(studio.settings.data_dir, episode_id)
    load_episode(studio, episode_id)
    print(f"qc_json={paths['qc_json']} exists={paths['qc_json'].is_file()}")
    print(f"qc_md={paths['qc_md']} exists={paths['qc_md'].is_file()}")
    print(f"package={paths['package']} exists={paths['package'].is_dir()}")
    print(f"costs={paths['costs']} exists={paths['costs'].is_file()}")
    return 0


def show_providers() -> int:
    print(f"Verified on {VERIFIED_ON}. Model ids can change. Confirm before a paid call.")
    for name, spec in PROVIDERS.items():
        print(f"\n{name}")
        print(f"  paid: {spec['paid']}")
        print(f"  model: {spec['model'] or '(none)'}")
        print(f"  endpoint: {spec['endpoint']}")
        print(f"  docs: {spec['docs']}")
        print(f"  fallback: {spec['manual_fallback']}")
    return 0


def configure(args) -> int:
    root = project_root()
    path = root / ".env"
    updates: dict[str, str] = {}
    if args.set:
        for item in args.set:
            if "=" not in item:
                print("Expected KEY=VALUE", file=sys.stderr)
                return 1
            key, value = item.split("=", 1)
            updates[key.strip()] = value
    elif not args.non_interactive:
        print("Enter values. Leave a line blank to keep the current one. Input is hidden for keys.")
        current = load_settings()
        for name in ("TMI_PROVIDER_MODE", "TMI_BUDGET_INR", "TMI_INR_PER_USD", "TMI_ALLOW_LIVE_RUN", *KEY_NAMES):
            hidden = name in KEY_NAMES
            prompt = f"{name} [{mask(current.key(name)) if hidden and current.key_set(name) else 'empty' if hidden else ''}]: "
            entered = getpass(prompt) if hidden else input(prompt)
            if entered:
                updates[name] = entered
    if not updates and args.non_interactive:
        if not path.exists():
            write_env_file(path, {"TMI_PROVIDER_MODE": "mock", "TMI_BUDGET_INR": "5000", "TMI_INR_PER_USD": "84", "TMI_ALLOW_LIVE_RUN": "0"})
        print(f"Wrote {path.name}. Keys are not printed.")
        return 0
    if path.is_file():
        from tmi.config import parse_env_text

        existing = parse_env_text(path.read_text(encoding="utf-8"))
    else:
        existing = {"TMI_PROVIDER_MODE": "mock", "TMI_BUDGET_INR": "5000", "TMI_INR_PER_USD": "84", "TMI_ALLOW_LIVE_RUN": "0"}
    existing.update(updates)
    save_settings_values(path, existing)  # API keys go to the OS vault
    print(f"Saved {path.name} with mode 600 where the system allows it.")
    for key, value in updates.items():
        shown = mask(value) if key in KEY_NAMES else value
        print(f"{key}={shown}")
    return 0


def agents_cmd(studio: Studio, args) -> int:
    if args.agents_cmd == "list":
        for agent in studio.db.agents():
            print(f"{agent['id']}  {agent['provider']:6}  {agent['name']}  [{agent['context_label']}]  {agent['model']}")
        return 0
    from tmi.agents import create_agent

    agent = create_agent(
        studio.db,
        name=args.name,
        provider=args.provider,
        model=args.model,
        context_label=args.context,
        system_prompt=args.prompt,
    )
    print(f"Created {agent['id']} {agent['name']}")
    return 0


def chat_cmd(studio: Studio, args) -> int:
    agent_id = args.agent
    found = studio.db.get_agent(agent_id)
    if not found:
        for agent in studio.db.agents():
            if agent["name"].lower() == args.agent.lower():
                agent_id = agent["id"]
                break
    if args.live_approval and not studio.jobs._threads:
        studio.jobs.start()
    result = studio.chat_now(agent_id, args.message, live_approval=args.live_approval)
    print(result["reply"])
    return 0


def episode_cmd(studio: Studio, args) -> int:
    if args.episode_cmd == "create":
        record = create_episode(studio, args.id, args.topic)
        print(f"Created {record['id']}")
        return 0
    if args.episode_cmd == "research-request":
        if not args.topic.strip():
            raise ValueError("A topic is required.")
        try:
            record = load_episode(studio, args.episode_id)
            if record["topic"] != args.topic:
                raise ValueError("Topic differs from the existing episode.")
        except NotFound:
            create_episode(studio, args.episode_id, args.topic)
        estimate = studio.settings.estimates[args.provider]
        row = studio.gate.request_spend(
            provider=args.provider, operation="search", amount_usd=estimate,
            episode_id=args.episode_id,
            note="One source search; results require human review before scripting.",
        )
        print(f"Requested {row['id']} for {args.provider} search. Estimated cap ${estimate:.4f}; no call sent. Grant it in Approvals, then run episode research-live.")
        return 0
    if args.episode_cmd == "research-live":
        result = start_live_research(
            studio, args.episode_id, topic=args.topic,
            approval_id=args.approval, provider=args.provider,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.episode_cmd in ("sources-template", "sources-approve", "script-request", "script-live"):
        from tmi.live_script import draft_reviewed_script, grant_source_review, prepare_source_review_template, request_script_draft

        if args.episode_cmd == "sources-template":
            print(prepare_source_review_template(studio, args.episode_id))
        elif args.episode_cmd == "sources-approve":
            print(json.dumps(grant_source_review(studio, args.episode_id), indent=2))
        elif args.episode_cmd == "script-request":
            print(json.dumps(request_script_draft(studio, args.episode_id, provider=args.provider), indent=2))
        else:
            print(json.dumps(draft_reviewed_script(
                studio, args.episode_id, provider=args.provider, approval_id=args.approval,
            ), ensure_ascii=False, indent=2))
        return 0
    if args.episode_cmd in ("voice-script-approve", "script-draft-promote", "voice-request", "voice-live"):
        from tmi.live_voice import approve_script_for_voice, draft_voice, promote_reviewed_script_draft, request_voice_draft

        if args.episode_cmd == "voice-script-approve":
            result = approve_script_for_voice(studio, args.episode_id)
        elif args.episode_cmd == "script-draft-promote":
            result = promote_reviewed_script_draft(studio, args.episode_id)
        elif args.episode_cmd == "voice-request":
            result = request_voice_draft(studio, args.episode_id)
        else:
            result = draft_voice(studio, args.episode_id, approval_id=args.approval)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.episode_cmd == "status":
        record = load_episode(studio, args.episode_id)
        print(json.dumps({"id": record["id"], "topic": record["topic"], "publish_ready": record["publish_ready"], "stages": record["stages"]}, ensure_ascii=False, indent=2))
        return 0
    if args.episode_cmd == "approve":
        row = studio.gate.grant_content(args.episode_id, args.stage, "Granted from the command line.")
        print(f"Granted {row['id']} for {args.stage}")
        return 0
    if args.dry_run:
        print(json.dumps({"dry_run": True, "episode_id": args.episode_id, "topic": args.topic, "mode": args.mode, "format": args.format, "duration_minutes": args.duration, "until": args.until, "auto": args.auto, "network_calls": 0, "paid_calls": 0, "files_written": 0}, ensure_ascii=False, indent=2))
        return 0
    if args.until != "complete" or args.format != "both" or args.duration != 10:
        raise ValueError("This release accepts --until/--format/--duration for planning, but execution currently supports only --until complete --format both --duration 10. No work started.")
    if args.auto and args.mode != "mock":
        raise ValueError("Live --auto is disabled until the manual live pipeline passes acceptance. No call was sent.")
    if args.background:
        if not studio.jobs._threads:
            studio.jobs.start()
        job_id = studio.enqueue_episode(
            args.episode_id,
            topic=args.topic,
            approve_visuals=args.approve_visuals,
            mode=args.mode,
        )
        print(f"Queued {job_id}. This command is not waiting for the render.")
        return 0
    result = run_episode(
        studio,
        args.episode_id,
        topic=args.topic,
        approve_visuals=args.approve_visuals,
        mode=args.mode,
    )
    print(result["status"])
    if result["status"] == "needs_approval":
        print(result["contact_sheet"])
        return 2
    qc = result.get("qc") or {}
    print(f"qc {qc.get('passed')}/{qc.get('total')} publish_ready={result.get('publish_ready')}")
    return 0 if qc.get("passed") == qc.get("total") else 2


def youtube_cmd(studio: Studio, args) -> int:
    paths = episode_paths(studio.settings.data_dir, args.episode_id)
    video = Path(args.file) if args.file else paths["long"]
    meta = {}
    if paths["metadata"].is_file():
        meta = json.loads(paths["metadata"].read_text(encoding="utf-8"))
    if args.privacy != REQUIRED_PRIVACY:
        from tmi.youtube import assert_private

        assert_private(args.privacy)
    result = start_resumable_upload(
        studio.settings,
        studio.gate,
        studio.transport,
        video_path=video,
        title=meta.get("title") or args.episode_id,
        description=meta.get("description") or "Unverified draft",
        tags=meta.get("tags") or ["draft"],
        privacy=args.privacy,
        approval_id=args.approval,
        episode_id=args.episode_id,
    )
    print(json.dumps({"privacyStatus": result.get("privacyStatus"), "video_id": result.get("video_id"), "bytes_posted": result.get("bytes_posted")}))
    return 0
