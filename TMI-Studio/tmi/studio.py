"""Wires the database, spend gate, and the two job lanes."""

from __future__ import annotations

from pathlib import Path

from tmi.agents import handle_chat, seed_agents
from tmi.catalog import PROVIDERS, VERIFIED_ON
from tmi.config import Settings, load_settings
from tmi.db import Database
from tmi.gate import Gate
from tmi.http_client import urllib_transport
from tmi.jobs import JobCancelled, JobRunner
from tmi.pipeline import run_episode, start_live_research
from tmi.redact import redact


class Studio:
    def __init__(self, settings: Settings, *, start_workers: bool = False, transport=None, stream_transport=None):
        self.settings = settings
        self.settings.data_dir.mkdir(parents=True, exist_ok=True)
        self.db = Database(self.settings.data_dir / "studio.db")
        self.db.interrupt_running_jobs()
        self.gate = Gate(self.settings, self.db)
        self.transport = transport or urllib_transport
        # Token streaming for chat replies. A custom (test) transport without a stream
        # transport keeps the classic non-streamed path.
        from tmi.streaming import urllib_stream_transport
        self.stream_transport = stream_transport or (urllib_stream_transport if transport is None else None)
        self.jobs = JobRunner(self.db, self.settings.secret_values())
        self.jobs.register("episode", self._episode_job)
        self.jobs.register("research", self._research_job)
        self.jobs.register("script", self._script_job)
        self.jobs.register("voice", self._voice_job)
        self.jobs.register("reviewed_episode", self._reviewed_episode_job, retryable=True)
        self.jobs.register("video_edit", self._video_edit_job, retryable=True)
        self.jobs.register("chat", self._chat_job)
        self.jobs.register("universal_inspection", self._universal_inspection_job)
        seed_agents(self.db)
        if not self.db.active_agent_id():
            self.db.set_active_agent_id(self.db.agents()[0]["id"])
        if start_workers:
            self.jobs.start()

    @classmethod
    def open(
        cls,
        project: Path | None = None,
        *,
        data_path: Path | None = None,
        env_file: Path | None = None,
        environ: dict | None = None,
        use_process_env: bool = True,
        start_workers: bool = False,
        transport=None,
        stream_transport=None,
    ) -> "Studio":
        settings = load_settings(
            project,
            env_file=env_file,
            environ=environ,
            use_process_env=use_process_env,
            data_path=data_path,
        )
        return cls(settings, start_workers=start_workers, transport=transport, stream_transport=stream_transport)

    def close(self) -> None:
        # A running FFmpeg/provider call cannot be killed safely from a thread.
        # Keep SQLite open until the process exits if a worker has not stopped.
        if self.jobs.stop():
            self.db.close()

    def log(self, message: str) -> str:
        clean = redact(message, self.settings.secret_values())
        path = self.settings.data_dir / "studio.log"
        with path.open("a", encoding="utf-8") as handle:
            handle.write(clean + "\n")
        return clean

    def enqueue_universal_inspection(self, task_id: str, *, agent_id: str | None = None,
                                     conversation_id: str | None = None) -> str:
        """Run a validated local inspection in the production lane."""
        from tmi.universal_tasks import task_snapshot

        if not any(item["id"] == task_id for item in task_snapshot(self)):
            raise ValueError("Inspection task does not exist")
        payload = {"task_id": task_id}
        if agent_id:
            payload["agent_id"] = agent_id
        if conversation_id:
            payload["conversation_id"] = conversation_id
        return self.jobs.enqueue("universal_inspection", payload, lane="production")

    def _universal_inspection_job(self, payload: dict) -> dict:
        from tmi.universal_tasks import prepare_task, run_file_inspection, transition_task, validate_task

        task_id = payload["task_id"]
        try:
            self.jobs.report_progress(0, 3, "Validating registered inputs")
            validation = validate_task(self, task_id)
            if validation["overall_status"] != "PASS":
                return {"task_id": task_id, "status": "BLOCKED", "validation": validation}
            self.jobs.report_progress(1, 3, "Planning local inspection")
            task = prepare_task(self, task_id)
            if task["status"] != "READY":
                return {"task_id": task_id, "status": task["status"]}
            self.jobs.report_progress(2, 3, "Creating and checking report")
            result = run_file_inspection(self, task_id)
            self.jobs.report_progress(3, 3, result["status"])
            return result
        except JobCancelled:
            task = self.db.universal_task(task_id)
            if task and task["status"] not in {"COMPLETED", "CANCELLED", "FAILED"}:
                transition_task(self, task_id, "CANCEL_REQUESTED", "Background job cancelled")
                transition_task(self, task_id, "CANCELLED", "Cancelled at a job checkpoint")
            raise
        except Exception as exc:
            task = self.db.universal_task(task_id)
            if task and task["status"] in {
                "RECEIVED", "INPUT_INSPECTION", "INPUT_VALIDATION", "TASK_CLASSIFICATION",
                "REQUIREMENTS_ANALYSIS", "PLAN_GENERATION", "RESOURCE_ESTIMATION",
                "APPROVAL_PENDING", "READY", "EXECUTING", "INTERMEDIATE_VALIDATION",
                "FINALIZATION", "OUTPUT_VALIDATION", "QUALITY_CONTROL", "DELIVERY",
            }:
                transition_task(self, task_id, "FAILED", f"Unexpected inspection error: {str(exc)[:700]}")
            raise

    def provider_status(self) -> dict:
        """Local configuration snapshot; no network or credential validation call."""
        agents = self.db.agents()
        return {
            "mode": self.settings.provider_mode,
            "catalog_checked_on": VERIFIED_ON,
            "connected": False,
            "network_test_performed": False,
            "agents": [
                {"id": agent["id"], "name": agent["name"], "provider": agent["provider"],
                 "model": agent["model"],
                 "key_configured": agent["provider"] == "ollama" or self.settings.key_set(
                     "OPENAI_API_KEY" if agent["provider"] == "openai" else "GEMINI_API_KEY"
                 ),
                 "catalog_default": PROVIDERS.get(agent["provider"] + "_chat", {}).get("model", ""),
                }
                for agent in agents
            ],
        }

    def active_agent(self) -> dict:
        agent_id = self.db.active_agent_id()
        agent = self.db.get_agent(agent_id) if agent_id else None
        if not agent:
            raise ValueError("No active agent. Create one before starting a job.")
        return agent

    def select_agent(self, agent_id: str) -> dict:
        self.db.set_active_agent_id(agent_id)
        return self.active_agent()

    def _episode_job(self, payload: dict) -> dict:
        result = run_episode(
            self,
            payload["episode_id"],
            topic=payload.get("topic"),
            approve_visuals=bool(payload.get("approve_visuals")),
            mode=payload.get("mode") or "mock",
            progress=self.jobs.report_progress,
        )
        agent_id = payload.get("agent_id")
        if agent_id and self.db.get_agent(agent_id):
            from tmi.pipeline import episode_paths
            from tmi.util import read_json, write_json

            episode = episode_paths(self.settings.data_dir, payload["episode_id"])["episode"]
            record = read_json(episode, default={}) or {}
            record["producer_agent_id"] = agent_id
            write_json(episode, record)
        return result

    def _chat_job(self, payload: dict) -> dict:
        conversation_id = payload.get("conversation_id") or self.db.active_conversation_id(payload["agent_id"])
        with self.db.message_scope(conversation_id):
            try:
                return handle_chat(
                    self,
                    self.jobs,
                    agent_id=payload["agent_id"],
                    text=payload["text"],
                    live_approval=payload.get("live_approval") or "",
                )
            except Exception as exc:
                self.db.add_message(payload["agent_id"], "assistant",
                                    f"Live chat failed: {self.log(str(exc))}", mock=False)
                raise

    def _research_job(self, payload: dict) -> dict:
        self.jobs.report_progress(0, 1, "Searching sources")
        result = start_live_research(
            self,
            payload["episode_id"],
            topic=payload["topic"],
            approval_id=payload["approval_id"],
            provider=payload["provider"],
        )
        self.jobs.report_progress(1, 1, "Source candidates saved")
        if payload.get("agent_id") and self.db.get_agent(payload["agent_id"]):
            conversation_id = payload.get("conversation_id") or self.db.active_conversation_id(payload["agent_id"])
            with self.db.message_scope(conversation_id):
                self.db.add_message(payload["agent_id"], "assistant",
                                    f"Research search complete: {result['candidate_count']} unverified source candidates "
                                    f"for {payload['episode_id']}. Review original sources and claims in Source review "
                                    "before requesting a script.", mock=False)
        return result

    def enqueue_live_research(self, episode_id: str, *, topic: str, provider: str, approval_id: str,
                              agent_id: str | None = None) -> str:
        if not approval_id:
            raise ValueError("Select a granted research approval before starting a live search.")
        conversation_id = self.db.active_conversation_id(agent_id) if agent_id else ""
        return self.jobs.enqueue(
            "research",
            {"episode_id": episode_id, "topic": topic, "provider": provider, "approval_id": approval_id,
             "agent_id": agent_id, "conversation_id": conversation_id},
            lane="production",
        )

    def _script_job(self, payload: dict) -> dict:
        from tmi.live_script import draft_reviewed_script

        self.jobs.report_progress(0, 1, "Drafting reviewed script")
        result = draft_reviewed_script(
            self, payload["episode_id"], provider=payload["provider"],
            approval_id=payload["approval_id"],
        )
        self.jobs.report_progress(1, 1, "Script draft saved")
        if payload.get("agent_id") and self.db.get_agent(payload["agent_id"]):
            conversation_id = payload.get("conversation_id") or self.db.active_conversation_id(payload["agent_id"])
            with self.db.message_scope(conversation_id):
                if result["status"] == "needs_review":
                    detail = (f"Telugu script draft saved for {payload['episode_id']}. "
                              "Review its claims and wording before approving narration.")
                else:
                    detail = (f"Script draft for {payload['episode_id']} needs revision: "
                              f"{result.get('reason', 'review the draft output')}.")
                self.db.add_message(payload["agent_id"], "assistant", detail, mock=False)
        return result

    def enqueue_script_draft(self, episode_id: str, *, provider: str, approval_id: str,
                             agent_id: str | None = None) -> str:
        if not approval_id:
            raise ValueError("Select a granted script approval before drafting.")
        conversation_id = self.db.active_conversation_id(agent_id) if agent_id else ""
        return self.jobs.enqueue(
            "script", {"episode_id": episode_id, "provider": provider, "approval_id": approval_id,
                       "agent_id": agent_id, "conversation_id": conversation_id},
            lane="production",
        )

    def _voice_job(self, payload: dict) -> dict:
        from tmi.live_voice import draft_voice

        self.jobs.report_progress(0, 1, "Generating narration draft")
        result = draft_voice(self, payload["episode_id"], approval_id=payload["approval_id"])
        self.jobs.report_progress(1, 1, "Narration draft saved")
        if payload.get("agent_id") and self.db.get_agent(payload["agent_id"]):
            conversation_id = payload.get("conversation_id") or self.db.active_conversation_id(payload["agent_id"])
            with self.db.message_scope(conversation_id):
                self.db.add_message(payload["agent_id"], "assistant",
                                    f"Bharadwaj narration draft saved for {payload['episode_id']}. "
                                    "Review the audio and aligned subtitles before using them in a render.", mock=False)
        return result

    def _reviewed_episode_job(self, payload: dict) -> dict:
        """Run only the reviewed local workflow; never fall into the mock fixture."""
        from tmi.pipeline import episode_paths, load_episode
        from tmi.reviewed_workflow import prepare_reviewed_episode

        episode_id = payload["episode_id"]
        self.jobs.report_progress(0, 1, "Checking reviewed inputs and rendering when approved")
        result = prepare_reviewed_episode(self, episode_id,
                                          episode_paths(self.settings.data_dir, episode_id),
                                          load_episode(self, episode_id))
        self.jobs.report_progress(1, 1, "Reviewed workflow checkpoint saved")
        agent_id = payload.get("agent_id")
        if agent_id and self.db.get_agent(agent_id):
            conversation_id = payload.get("conversation_id") or self.db.active_conversation_id(agent_id)
            with self.db.message_scope(conversation_id):
                self.db.add_message(agent_id, "assistant",
                                    f"Reviewed production for {episode_id} reached {result.get('stage', 'the next checkpoint')}: "
                                    f"{result.get('reason', result.get('status', 'inspect the package'))}. "
                                    "Final owner QC remains required.", mock=False)
        return result

    def enqueue_reviewed_episode(self, episode_id: str, *, agent_id: str) -> str:
        from tmi.production_plan import inspect_documentary_plan

        snapshot = inspect_documentary_plan(self, episode_id)
        if not snapshot["ready_for_render"] or not self.gate.content_granted(episode_id, "render"):
            raise ValueError("Reviewed assets, voice and render approval are required before local rendering")
        conversation_id = self.db.active_conversation_id(agent_id)
        for job in self.db.jobs(500):
            payload = job.get("payload") or {}
            if (job["kind"] == "reviewed_episode" and job["status"] in {"queued", "running"}
                    and payload.get("episode_id") == episode_id):
                return job["id"]
        return self.jobs.enqueue("reviewed_episode",
                                 {"episode_id": episode_id, "agent_id": agent_id,
                                  "conversation_id": conversation_id}, lane="production")

    def _video_edit_job(self, payload: dict) -> dict:
        from tmi.chat_edit import run_edit_job

        conversation_id = payload.get("conversation_id") or self.db.active_conversation_id(payload["agent_id"])
        with self.db.message_scope(conversation_id):
            try:
                self.jobs.report_progress(0, 1, "Rendering video edit")
                result = run_edit_job(self, payload)
                self.jobs.report_progress(1, 1, "Edited export validated")
            except JobCancelled:
                self.db.add_message(payload["agent_id"], "assistant",
                                    "Video edit cancelled before the next work step.", mock=False)
                raise
            except Exception as exc:
                self.db.add_message(payload["agent_id"], "assistant",
                                    f"Video edit failed: {self.log(str(exc))}", mock=False)
                raise
            outputs = result.get("outputs") or [result["output"]]
            for output in outputs:
                self.db.add_message(payload["agent_id"], "assistant",
                                    f"Video edit complete: {output} · QC passed. Original preserved.",
                                    mock=False)
            return result

    def enqueue_voice_draft(self, episode_id: str, *, approval_id: str,
                            agent_id: str | None = None) -> str:
        if not approval_id:
            raise ValueError("Select a granted voice approval before narration.")
        conversation_id = self.db.active_conversation_id(agent_id) if agent_id else ""
        return self.jobs.enqueue(
            "voice", {"episode_id": episode_id, "approval_id": approval_id,
                      "agent_id": agent_id, "conversation_id": conversation_id}, lane="production",
        )

    def enqueue_chat(self, agent_id: str | None, text: str, *, live_approval: str = "") -> str:
        agent_id = agent_id or self.active_agent()["id"]
        return self.jobs.enqueue(
            "chat",
            {"agent_id": agent_id, "conversation_id": self.db.active_conversation_id(agent_id),
             "text": text, "live_approval": live_approval},
            lane="interactive",
        )

    def enqueue_episode(self, episode_id: str, *, topic: str, approve_visuals: bool = False, mode: str = "mock", agent_id: str | None = None) -> str:
        agent_id = agent_id or self.active_agent()["id"]
        return self.jobs.enqueue(
            "episode",
            {
                "episode_id": episode_id,
                "topic": topic,
                "approve_visuals": approve_visuals,
                "mode": mode,
                "agent_id": agent_id,
            },
            lane="production",
        )

    def chat_now(self, agent_id: str, text: str, *, live_approval: str = "") -> dict:
        return handle_chat(self, self.jobs, agent_id=agent_id, text=text, live_approval=live_approval)
