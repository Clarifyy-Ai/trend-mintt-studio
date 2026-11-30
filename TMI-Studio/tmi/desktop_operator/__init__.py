"""Module 32 - Universal Desktop AI Operator.

Press a global hotkey over any Windows app; TMI reads that app (UI Automation, Windows OCR, optional
local vision), acts in it through the ComputerActionEngine (UIA patterns -> keyboard -> verified
mouse), verifies, and reports. See docs/DESKTOP_OPERATOR.md.
"""
from tmi.desktop_operator.service import AGENT_ID, DesktopOperator, get_operator, set_operator

__all__ = ["AGENT_ID", "DesktopOperator", "get_operator", "set_operator"]
