"""Tools an orchestrated agent may be granted: the Auto chat tools, wrapped for AgentRuntime.

Same wrapping as ``tmi.agent.studio`` (self-gated: their own spend/confirm/secret cards are the
owner approval; safety-policy "deny" still wins). Other packages can add tools with
``register_provider(fn)`` where ``fn(studio) -> list[AgentTool]``.
"""

from __future__ import annotations

from typing import Callable

from tmi.agent.runtime import AgentTool, from_auto_tool

_PROVIDERS: list[Callable] = []


def register_provider(fn: Callable) -> None:
    if fn not in _PROVIDERS:
        _PROVIDERS.append(fn)


DOCUMENT_TOOLS = ("doc_read", "doc_extract_tables", "doc_compare", "doc_create_word", "doc_create_excel",
                  "doc_create_pptx", "doc_create_pdf", "doc_convert")


def document_tools(ctx) -> list[AgentTool]:
    """tmi.documents TOOLS (handler(ctx, args), errors returned not raised) as AgentTools.

    Not self-gated: the safety policy decides allow/ask/deny for every call. ``ctx`` is the studio
    (or {"data_dir": ...}); reads stay inside the data folder, outputs are versioned deliverables."""
    try:
        from tmi.documents.tools import TOOLS
    except Exception:  # noqa: BLE001 - package optional
        return []
    out = []
    for spec in TOOLS:
        def handler(run, args, _h=spec["handler"]):
            return _h(ctx, args)
        out.append(AgentTool(spec["name"], spec.get("description", ""),
                             spec.get("parameters") or {"type": "object", "properties": {}}, handler,
                             risk_class="document", strict=False))
    return out


def catalog(studio, data_dir=None) -> dict[str, AgentTool]:
    out: dict[str, AgentTool] = {}
    if studio is None:
        for t in document_tools({"data_dir": str(data_dir)} if data_dir else None):
            out[t.name] = t
        return out
    from tmi import auto_agent

    autos = list(auto_agent.HIGH_LEVEL) + list(auto_agent.EXTRA_TOOLS)
    if auto_agent.desktop_available():
        autos += list(auto_agent.DESKTOP_TOOLS)
    for t in autos:
        out[t.name] = from_auto_tool(t, studio, self_gated=True)
    try:
        from tmi.agent.studio import memory_tools
        for t in memory_tools(studio):
            out.setdefault(t.name, t)
    except Exception:  # noqa: BLE001
        pass
    for t in document_tools(studio):
        out.setdefault(t.name, t)
    for fn in list(_PROVIDERS):
        try:
            for t in fn(studio) or []:
                out.setdefault(t.name, t)
        except Exception:  # noqa: BLE001 - a broken provider never breaks orchestration
            pass
    return out


def describe(tools: dict[str, AgentTool]) -> list[dict]:
    return [{"name": n, "description": t.description} for n, t in sorted(tools.items())]


DJ_TOOLS = ("dj_analyze_tracks", "dj_plan_mix", "dj_render_mix")


def dj_approved_dirs(studio) -> list[str]:
    """Folders the owner approved for the DJ tools (operator setting ``approved_dirs``; data folder always)."""
    try:
        from tmi.desktop_operator.settings import OperatorSettings
        return list(OperatorSettings(studio.settings.data_dir).get("approved_dirs") or [])
    except Exception:  # noqa: BLE001
        return []


def dj_tools(studio) -> list[AgentTool]:
    """tmi.tools.dj_mix TOOLS (free, local) as AgentTools. ctx carries settings/data_dir plus the
    owner-approved music folders; analyse/plan are read-only, render writes only under data/media."""
    try:
        from tmi.tools.dj_mix import TOOLS
    except Exception:  # noqa: BLE001 - optional (needs ffmpeg/numpy)
        return []
    out = []
    for spec in TOOLS:
        def handler(run, args, _h=spec["handler"]):
            ctx = {"settings": getattr(studio, "settings", None), "approved_dirs": dj_approved_dirs(studio),
                   "allowed_paths": list(((run or {}).get("ctx") or {}).get("allowed_paths") or [])}
            if getattr(studio, "settings", None) is not None:
                ctx["data_dir"] = str(studio.settings.data_dir)
            try:
                return _h(ctx, args)
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
        out.append(AgentTool(spec["name"], spec.get("description", ""),
                             spec.get("parameters") or {"type": "object", "properties": {}}, handler,
                             risk_class="document" if spec["name"] == "dj_render_mix" else "read", strict=False))
    return out


register_provider(dj_tools)


def _desktop_operator_tools(studio) -> list[AgentTool]:
    """Screen-Aware operator tools (tmi.desktop_operator); Windows desktop only, optional."""
    try:
        from tmi.desktop_operator.tools import provider
    except Exception:  # noqa: BLE001
        return []
    return provider(studio)


register_provider(_desktop_operator_tools)
