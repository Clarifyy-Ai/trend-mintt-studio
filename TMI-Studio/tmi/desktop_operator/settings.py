"""Operator settings (JSON in <data>/desktop_operator/settings.json) and the privacy exclusion list."""
from __future__ import annotations

import copy
import json
import re
import threading
from pathlib import Path

# Process-name / window-title regexes that are NEVER captured, read or controlled.
DEFAULT_EXCLUDED_PROCESSES = [
    r"1password", r"bitwarden", r"keepass", r"lastpass", r"dashlane", r"enpass", r"nordpass", r"roboform",
    r"^keeper", r"proton ?pass", r"authy", r"authenticator", r"bank", r"wallet", r"^exodus", r"ledger ?live",
    r"^consent\.exe$", r"credentialuibroker", r"^logonui", r"^lockapp", r"securityhealth", r"^winlogon",
]
DEFAULT_EXCLUDED_TITLES = [
    r"user account control", r"windows security", r"credential", r"^sign in", r"password manager",
    r"\bnet ?banking\b", r"\bonline banking\b", r"\bbank\b", r"\bpaypal\b", r"crypto wallet",
]

RETENTION = ("delete_after_task", "keep_24h", "keep")
GRANT_MODES = ("ask", "session", "deny")

DEFAULTS: dict = {
    "hotkey": "ctrl+shift+space",            # global: open the overlay over the active app
    "hotkey_fallbacks": ["ctrl+alt+space", "ctrl+shift+f12"],
    "ptt_hotkey": "ctrl+alt+shift+space",    # global push-to-talk (hold)
    "stop_hotkey": "pause",                  # registered only while the AI is acting
    "hotkeys_enabled": True,
    "overlay": {"width": 420, "height": 600, "compact_height": 132, "opacity": 1.0, "x": None, "y": None},
    "tray_enabled": True,
    "keep_running_in_background": False,     # closing the main window hides it instead of quitting
    "start_with_windows": False,             # only ever changed by the owner (HKCU Run key)
    "capture_retention": "delete_after_task",
    "excluded_processes": list(DEFAULT_EXCLUDED_PROCESSES),
    "excluded_titles": list(DEFAULT_EXCLUDED_TITLES),
    "default_grant": "ask",
    "ocr_language": "",                      # "" = user profile languages
    "uia_max_nodes": 150,
    "uia_max_depth": 7,
    "approved_dirs": [],                     # owner-approved folders (e.g. music) the DJ tools may read
}


def _valid_regex(p) -> bool:
    try:
        re.compile(str(p))
        return True
    except re.error:
        return False


class OperatorSettings:
    def __init__(self, root: Path | None):
        self.path = Path(root) / "desktop_operator" / "settings.json" if root else None
        self._lock = threading.RLock()
        self._data = copy.deepcopy(DEFAULTS)
        if self.path and self.path.is_file():
            try:
                saved = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(saved, dict):
                    self._merge(saved, strict=False)
            except Exception:  # noqa: BLE001 - corrupt file: keep defaults
                pass

    def get(self, key: str, default=None):
        with self._lock:
            return copy.deepcopy(self._data.get(key, default))

    def all(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._data)

    def _merge(self, body: dict, strict: bool = True) -> None:
        for k, v in body.items():
            if k not in DEFAULTS:
                if strict:
                    raise ValueError(f"unknown setting {k!r}")
                continue
            if k in ("hotkey", "ptt_hotkey", "stop_hotkey"):
                from tmi.desktop_operator.hotkey import parse_hotkey
                if v:
                    parse_hotkey(str(v))  # raises ValueError
                v = str(v or "")
            elif k == "hotkey_fallbacks":
                from tmi.desktop_operator.hotkey import parse_hotkey
                v = [str(x) for x in (v or [])][:5]
                for x in v:
                    parse_hotkey(x)
            elif k == "capture_retention" and v not in RETENTION:
                raise ValueError(f"capture_retention must be one of {RETENTION}")
            elif k == "default_grant" and v not in GRANT_MODES:
                raise ValueError(f"default_grant must be one of {GRANT_MODES}")
            elif k in ("excluded_processes", "excluded_titles"):
                if not isinstance(v, list) or not all(_valid_regex(x) for x in v):
                    raise ValueError(f"{k} must be a list of regular expressions")
                v = [str(x)[:120] for x in v][:200]
            elif k == "overlay":
                if not isinstance(v, dict):
                    raise ValueError("overlay must be an object")
                cur = dict(self._data["overlay"])
                for ok, ov in v.items():
                    if ok in cur:
                        cur[ok] = ov if ov is None else (float(ov) if ok == "opacity" else int(ov))
                cur["opacity"] = max(0.3, min(1.0, float(cur["opacity"])))
                v = cur
            elif k == "approved_dirs":
                if not isinstance(v, list) or not all(isinstance(x, str) and len(x) < 500 for x in v):
                    raise ValueError("approved_dirs must be a list of folder paths")
                v = [x for x in v if x.strip()][:50]
            elif k in ("uia_max_nodes", "uia_max_depth"):
                v = max(5, min(600 if k == "uia_max_nodes" else 15, int(v)))
            elif isinstance(DEFAULTS[k], bool):
                v = bool(v)
            self._data[k] = v

    def update(self, body: dict) -> dict:
        if not isinstance(body, dict):
            raise ValueError("settings body must be an object")
        with self._lock:
            trial = OperatorSettings(None)
            trial._data = copy.deepcopy(self._data)
            trial._merge(body)  # validate everything before touching the real data
            self._data = trial._data
            self._save()
            return self.all()

    def _save(self) -> None:
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    # ---- privacy
    def is_excluded(self, process: str = "", title: str = "") -> bool:
        proc, ttl = (process or "").lower(), (title or "").lower()
        with self._lock:
            procs, titles = list(self._data["excluded_processes"]), list(self._data["excluded_titles"])
        if proc and any(re.search(p, proc, re.I) for p in procs):
            return True
        return bool(ttl and any(re.search(p, ttl, re.I) for p in titles))
