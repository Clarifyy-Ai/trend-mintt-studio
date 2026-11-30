"""Multi-agent orchestrator (Chief of Staff planner + specialist agents on tmi.agent.AgentRuntime).

See docs/API_ORCHESTRATOR.md for the HTTP API and event stream.
"""

from tmi.orchestrator.agents import BUILTIN, BUILTIN_IDS, AgentRegistry
from tmi.orchestrator.engine import STATUSES, TERMINAL, TRANSITIONS, Orchestrator, clamp_limits, get_orchestrator
from tmi.orchestrator.escalation import assess
from tmi.orchestrator.plan import PlanError, validate_plan

__all__ = ["BUILTIN", "BUILTIN_IDS", "AgentRegistry", "Orchestrator", "PlanError", "STATUSES", "TERMINAL",
           "TRANSITIONS", "assess", "clamp_limits", "get_orchestrator", "validate_plan"]
