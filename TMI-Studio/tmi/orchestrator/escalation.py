"""Should an Auto chat message stay single-agent or go to the orchestrator? Zero-token heuristic."""

from __future__ import annotations

import re

from tmi.orchestrator.agents import _KEYWORDS

THRESHOLD = 3
_SEQUENCE = re.compile(r"\b(then|after that|afterwards|next,|finally|and also|as well as|followed by)\b", re.I)
_NUMBERED = re.compile(r"^\s*(\d+[.)]|[-*•])\s+\S", re.M)
_TEAM = re.compile(r"\b(team of agents|agents?|orchestrat\w*|delegate|plan (it|this) out|step[- ]by[- ]step plan|"
                   r"multi[- ]step|end[- ]to[- ]end|full (campaign|report|launch|project))\b", re.I)
_DELIVERABLES = re.compile(r"\b(report|deck|slides|spreadsheet|document|doc|summary|thumbnail|image|video|"
                           r"script|post|email draft|plan|table|chart|code|website|landing page)s?\b", re.I)


def assess(text: str) -> dict:
    """{"mode": "orchestrator"|"single", "score": int, "reasons": [...]}"""
    text = (text or "").strip()
    reasons: list[str] = []
    score = 0
    if not text or text.startswith("/"):
        return {"mode": "single", "score": 0, "reasons": ["empty or slash command"]}
    low = text.lower()
    roles = sorted(r for r, pat in _KEYWORDS.items() if re.search(pat, low))
    if len(roles) >= 2:
        score += 2 if len(roles) >= 3 else 1
        reasons.append(f"needs several specialists: {', '.join(roles)}")
    seq = len(_SEQUENCE.findall(text))
    if seq:
        score += min(2, seq)
        reasons.append("has sequenced steps")
    numbered = len(_NUMBERED.findall(text))
    if numbered >= 2:
        score += 2
        reasons.append(f"{numbered} listed items")
    if _TEAM.search(text):
        score += 2
        reasons.append("asks for a plan / several agents")
    deliverables = {m.lower().rstrip("s") for m in _DELIVERABLES.findall(text)}
    if len(deliverables) >= 2:
        score += 1
        reasons.append(f"several deliverables: {', '.join(sorted(deliverables))}")
    if len(text) > 400:
        score += 1
        reasons.append("long request")
    return {"mode": "orchestrator" if score >= THRESHOLD else "single", "score": score, "reasons": reasons}
