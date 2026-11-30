"""One real 2-subtask orchestrated run on local Ollama (free). Skipped when Ollama/model is unavailable.

No cloud keys are present (use_process_env=False, hermetic env), so nothing paid can be reached.
The plan is fixed so the run always has two dependent subtasks; both subtasks go through the real
GatedLLM -> Router(ollama only) -> gate.run_free path.
"""

from __future__ import annotations

import json

import pytest

from tmi import providers as prov
from tmi.llm.types import ChatResponse, Usage
from tmi.orchestrator import Orchestrator
from tmi.studio import Studio


def test_real_ollama_two_subtasks(tmp_path):
    studio = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False,
                         environ={"TMI_PROVIDER_MODE": "live", "TMI_OLLAMA_FALLBACK": "1",
                                  "TMI_OLLAMA_MODEL": "qwen2.5:7b"})
    try:
        status = prov.ollama_status(studio.settings, refresh=True)
        if not status.get("model_installed"):
            pytest.skip(f"Ollama qwen2.5:7b not available: {status.get('detail')}")
        assert not prov.any_cloud_key(studio.settings)
        plan = json.dumps({"summary": "list then pick", "subtasks": [
            {"id": "s1", "title": "List fruits", "agent": "spreadsheet",
             "inputs": "List exactly three common fruits, one per line. No other text.", "depends_on": []},
            {"id": "s2", "title": "Pick one", "agent": "voice", "depends_on": ["s1"],
             "inputs": "From the earlier list, name the one fruit you like best in one short sentence."}]})
        orch = Orchestrator(studio)

        def factory(*, task, subtask, agent, purpose):
            if purpose != "plan":
                return None  # real route: GatedLLM -> Router(ollama only) -> gate.run_free

            class Fixed:
                def complete(self, request, **kw):
                    return ChatResponse(plan, [], Usage(0, 0), "stop", "fixed", "plan", cost_usd=0.0)
            return Fixed()
        orch.llm_factory = factory
        tid = orch.create_task("List fruits, then pick a favourite, as a team of agents", mode="orchestrate",
                               limits={"max_steps": 2, "max_seconds": 300, "max_retries": 0})["id"]
        task = orch.run(tid)
        assert task["status"] == "completed", (task["errors"], task["notice"])
        subs = task["plan"]["subtasks"]
        assert [s["provider"] for s in subs] == ["ollama", "ollama"]
        assert all(s["output"].strip() for s in subs)
        assert task["usage"]["cost_usd"] == 0.0
        ledger = [r for r in studio.db.ledger() if r["provider"] == "ollama"]
        assert len(ledger) >= 2 and all(float(r["actual_usd"] or 0) == 0 for r in ledger)
    finally:
        studio.close()
