"""Manual, non-destructive reference edit smoke test. No provider calls."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from tmi.chat_edit import attach_video, current_attachment
from tmi.paths import project_root
from tmi.studio import Studio


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("output_data", type=Path)
    parser.add_argument("--followup", action="store_true", help="Edit the active video from a prior run")
    args = parser.parse_args()
    studio = Studio.open(
        project_root(), data_path=args.output_data, env_file=args.output_data / "missing.env",
        environ={"TMI_PROVIDER_MODE": "mock"}, use_process_env=False, start_workers=True,
    )
    try:
        agent_id = studio.active_agent()["id"]
        attached = current_attachment(studio, agent_id) if args.followup else attach_video(studio, agent_id, args.source)
        if not attached:
            raise ValueError("No active video project for follow-up edit")
        instruction = "Trim first 1 seconds from my video" if args.followup else "Make this video 5 seconds"
        reply = studio.chat_now(agent_id, instruction)
        job_id = reply.get("job_id")
        if not job_id:
            raise RuntimeError(f"No edit job was queued: {reply['reply']}")
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            job = studio.db.get_job(job_id)
            if job and job["status"] in ("done", "error"):
                break
            time.sleep(0.5)
        else:
            raise TimeoutError("Reference edit did not finish within 180 seconds")
        if job["status"] != "done":
            raise RuntimeError(job["error"] or "Reference edit failed")
        result = json.loads(job["result"])
        project = current_attachment(studio, agent_id)
        print(json.dumps({
            "instruction": instruction,
            "source": str(args.source), "source_bytes": args.source.stat().st_size,
            "project_id": attached["project_id"], "job_id": job_id,
            "output": result["output"], "qc": result["qc"],
            "original_preserved": Path(attached["source_video"]).is_file(),
            "active_video": project["active_video"],
        }, ensure_ascii=False, indent=2))
        return 0
    finally:
        studio.close()


if __name__ == "__main__":
    raise SystemExit(main())
