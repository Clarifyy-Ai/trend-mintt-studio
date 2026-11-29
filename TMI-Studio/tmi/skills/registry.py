"""Skill registry. Layout under <data_dir>/skills/:

    installed/<name>/SKILL.md (+ helper files)      user/approved skills (current version)
    drafts/<name>/SKILL.md                           pending_review proposals
    versions/<name>/<n>/...                          immutable snapshots
    registry.json                                    status, enabled-per-bot, run stats

Built-in skills are read (never written) from an optional builtin_dir such as the repo's skills/.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from tmi import paths
from tmi.redact import redact

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
FAILURE_FLAG_THRESHOLD = 3
MAX_HELPER_BYTES = 512 * 1024

# box_executor(skill_name, helper_path, args) -> dict. Must run in the sandbox box.
BoxExecutor = Callable[[str, Path, dict], dict]
# runner(skill: dict, inputs: dict) -> dict  (an LLM/agent run that follows the skill body)
SkillRunner = Callable[[dict, dict], dict]


class SkillError(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _scalar(v: str):
    v = v.strip()
    if v.startswith("[") and v.endswith("]"):
        return [x.strip().strip("'\"") for x in v[1:-1].split(",") if x.strip()]
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
        return v[1:-1]
    return v


def parse_skill_md(text: str) -> tuple[dict, str]:
    """Parse '---' front-matter (simple key: value, [a, b] lists, '- item' lists) and the body."""
    text = (text or "").lstrip("﻿")
    meta: dict = {}
    if not text.startswith("---"):
        return meta, text.strip()
    end = text.find("\n---", 3)
    if end < 0:
        raise SkillError("unterminated front-matter")
    current = None
    for line in text[3:end].splitlines():
        if not line.strip() or line.strip().startswith("#"):
            continue
        m = re.match(r"^\s*-\s+(.*)$", line)
        if m and current:
            if not isinstance(meta.get(current), list):
                meta[current] = []
            meta[current].append(_scalar(m.group(1)))
            continue
        m = re.match(r"^([A-Za-z_][\w-]*)\s*:\s*(.*)$", line)
        if m:
            current = m.group(1)
            meta[current] = _scalar(m.group(2)) if m.group(2).strip() else []
    body = text[end + 4:].lstrip("\r\n")
    return meta, body.strip()


def render_skill_md(meta: dict, body: str) -> str:
    lines = ["---"]
    for k, v in meta.items():
        if isinstance(v, list):
            lines.append(f"{k}: [{', '.join(str(x) for x in v)}]")
        else:
            lines.append(f"{k}: {v}")
    lines += ["---", "", body.strip(), ""]
    return "\n".join(lines)


def _atomic_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def _safe_rel(name: str) -> str:
    p = Path(name)
    if p.is_absolute() or ".." in p.parts or not name or name.upper() == "SKILL.MD":
        raise SkillError(f"bad helper file name {name!r}")
    return p.as_posix()


def _mock_runner(skill: dict, inputs: dict) -> dict:
    return {"ok": True, "output": f"[mock] would follow skill {skill['name']!r} with inputs {sorted(inputs)}"}


class SkillRegistry:
    def __init__(self, root: Path | str | None = None, *, builtin_dir: Path | str | None = None,
                 runner: SkillRunner | None = None, box_executor: BoxExecutor | None = None):
        self.root = Path(root) if root is not None else paths.data_dir() / "skills"
        self.builtin_dir = Path(builtin_dir) if builtin_dir else None
        self.runner = runner or _mock_runner
        self.box_executor = box_executor
        self._lock = threading.RLock()
        for d in ("installed", "drafts", "versions"):
            (self.root / d).mkdir(parents=True, exist_ok=True)
        self._reg_path = self.root / "registry.json"

    # --------------------------------------------------------------- state ---
    def _state(self) -> dict:
        try:
            return json.loads(self._reg_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"skills": {}}

    def _save(self, st: dict) -> None:
        _atomic_json(self._reg_path, st)

    def _entry(self, st: dict, name: str) -> dict:
        return st["skills"].setdefault(name, {"status": "active", "version": 0, "enabled": True, "bots": {},
                                              "runs": 0, "failures": 0, "consecutive_failures": 0,
                                              "flagged": False, "source": "user", "history": []})

    # ---------------------------------------------------------- discovery ---
    def _dir_for(self, name: str) -> tuple[Path, str] | None:
        p = self.root / "installed" / name
        if (p / "SKILL.md").exists():
            return p, "user"
        if self.builtin_dir and (self.builtin_dir / name / "SKILL.md").exists():
            return self.builtin_dir / name, "builtin"
        return None

    def _names(self) -> list[str]:
        names = {p.name for p in (self.root / "installed").iterdir() if (p / "SKILL.md").exists()}
        if self.builtin_dir and self.builtin_dir.is_dir():
            names |= {p.name for p in self.builtin_dir.iterdir() if (p / "SKILL.md").exists()}
        return sorted(names)

    def _describe(self, name: str, st: dict | None = None) -> dict | None:
        found = self._dir_for(name)
        if not found:
            return None
        folder, source = found
        meta, _ = parse_skill_md((folder / "SKILL.md").read_text(encoding="utf-8"))
        e = (st or self._state())["skills"].get(name, {})
        return {"name": name, "description": meta.get("description", ""), "triggers": meta.get("triggers", []),
                "tools": meta.get("tools", []), "version": meta.get("version", e.get("version", 1)),
                "source": source, "enabled": e.get("enabled", True), "bots": e.get("bots", {}),
                "runs": e.get("runs", 0), "failures": e.get("failures", 0), "flagged": e.get("flagged", False),
                "helpers": sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*")
                                  if p.is_file() and p.name != "SKILL.md")}

    def list(self, *, bot: str | None = None, include_disabled: bool = True) -> list[dict]:
        st = self._state()
        out = []
        for n in self._names():
            d = self._describe(n, st)
            if d and (include_disabled or self.is_enabled(n, bot=bot, _st=st)):
                out.append(d)
        return out

    def is_enabled(self, name: str, *, bot: str | None = None, _st: dict | None = None) -> bool:
        e = (_st or self._state())["skills"].get(name, {})
        if bot and bot in e.get("bots", {}):
            return bool(e["bots"][bot])
        return bool(e.get("enabled", True))

    def index(self, *, bot: str | None = None) -> list[dict]:
        """What sits in the model context: only names + descriptions of enabled skills."""
        return [{"name": d["name"], "description": d["description"]}
                for d in self.list(bot=bot, include_disabled=False)]

    def index_text(self, *, bot: str | None = None) -> str:
        items = self.index(bot=bot)
        return "\n".join(f"- {i['name']}: {i['description']}" for i in items)

    def load(self, name: str) -> dict:
        """skills.load: full body + metadata, loaded on demand."""
        found = self._dir_for(name)
        if not found:
            raise SkillError(f"unknown skill {name!r}")
        meta, body = parse_skill_md((found[0] / "SKILL.md").read_text(encoding="utf-8"))
        if str(meta.get("version", "")).isdigit():
            meta["version"] = int(meta["version"])
        d = self._describe(name)
        d.update({"meta": meta, "body": body})
        return d

    def match(self, text: str, *, bot: str | None = None) -> list[str]:
        """Cheap trigger match: skills whose trigger phrase appears in text."""
        low = (text or "").lower()
        out = []
        for d in self.list(bot=bot, include_disabled=False):
            trig = d["triggers"] if isinstance(d["triggers"], list) else [d["triggers"]]
            if any(t and str(t).lower() in low for t in trig):
                out.append(d["name"])
        return out

    # ----------------------------------------------------------- authoring ---
    def _write_folder(self, folder: Path, meta: dict, body: str, helpers: dict[str, str] | None) -> None:
        if folder.exists():
            shutil.rmtree(folder)
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(render_skill_md(meta, body), encoding="utf-8")
        for rel, content in (helpers or {}).items():
            rel = _safe_rel(rel)
            data = content.encode("utf-8") if isinstance(content, str) else bytes(content)
            if len(data) > MAX_HELPER_BYTES:
                raise SkillError(f"helper {rel} too large")
            target = folder / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)

    def propose(self, name: str, description: str, body: str, helper_files: dict[str, str] | None = None, *,
                triggers: list[str] | None = None, tools: list[str] | None = None,
                proposed_by: str = "agent") -> dict:
        """skills.propose: create a pending_review draft card. Nothing becomes active until approved."""
        if not NAME_RE.match(name or ""):
            raise SkillError("name must be lowercase letters, digits, - or _")
        if not (description or "").strip() or not (body or "").strip():
            raise SkillError("description and body are required")
        cur = self._dir_for(name)
        meta = {"name": name, "description": redact(description.strip()), "triggers": triggers or [],
                "tools": tools or []}
        with self._lock:
            self._write_folder(self.root / "drafts" / name, meta, redact(body), helper_files)
            draft_meta = {"status": "pending_review", "proposed_by": proposed_by, "proposed_at": _now(),
                          "updates": cur[0].name if cur else None}
            _atomic_json(self.root / "drafts" / name / ".draft.json", draft_meta)
        return self.get_draft(name)

    def list_drafts(self) -> list[dict]:
        return [self.get_draft(p.name) for p in sorted((self.root / "drafts").iterdir()) if (p / "SKILL.md").exists()]

    def get_draft(self, name: str) -> dict:
        folder = self.root / "drafts" / name
        if not (folder / "SKILL.md").exists():
            raise SkillError(f"no draft {name!r}")
        skill_md = (folder / "SKILL.md").read_text(encoding="utf-8")
        meta, body = parse_skill_md(skill_md)
        try:
            info = json.loads((folder / ".draft.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            info = {"status": "pending_review"}
        current = None
        if self._dir_for(name):
            current = (self._dir_for(name)[0] / "SKILL.md").read_text(encoding="utf-8")
        helpers = {p.relative_to(folder).as_posix(): p.read_text(encoding="utf-8", errors="replace")
                   for p in folder.rglob("*") if p.is_file() and p.name not in ("SKILL.md", ".draft.json")}
        return {"name": name, "meta": meta, "body": body, "skill_md": skill_md, "helpers": helpers,
                "current_skill_md": current, "is_update": current is not None, **info}

    def approve(self, name: str, *, reviewer: str = "owner", edits: dict | None = None) -> dict:
        """Owner approval: install the draft as a new version (optionally with edited body/description)."""
        draft = self.get_draft(name)
        meta, body = dict(draft["meta"]), draft["body"]
        if edits:
            if edits.get("description"):
                meta["description"] = redact(edits["description"])
            if edits.get("body"):
                body = redact(edits["body"])
        with self._lock:
            st = self._state()
            e = self._entry(st, name)
            e["version"] = int(e.get("version", 0)) + 1
            meta["version"] = e["version"]
            dest = self.root / "installed" / name
            self._write_folder(dest, meta, body, draft["helpers"])
            snap = self.root / "versions" / name / str(e["version"])
            if snap.exists():
                shutil.rmtree(snap)
            shutil.copytree(dest, snap)
            e.update({"status": "active", "source": "user", "flagged": False, "consecutive_failures": 0})
            e["history"].append({"version": e["version"], "approved_by": reviewer, "at": _now(),
                                 "proposed_by": draft.get("proposed_by")})
            self._save(st)
            shutil.rmtree(self.root / "drafts" / name)
        return self.load(name)

    def reject(self, name: str) -> bool:
        folder = self.root / "drafts" / name
        if not folder.exists():
            return False
        shutil.rmtree(folder)
        return True

    def install(self, name: str, description: str, body: str, helper_files: dict[str, str] | None = None,
                **kw) -> dict:
        """Owner-authored skill: propose + approve in one step (owner is the reviewer)."""
        self.propose(name, description, body, helper_files, proposed_by="owner", **kw)
        return self.approve(name, reviewer="owner")

    def import_folder(self, folder: Path | str) -> dict:
        """Import a skill folder (e.g. an unzipped download) as a draft for review."""
        folder = Path(folder)
        meta, body = parse_skill_md((folder / "SKILL.md").read_text(encoding="utf-8"))
        name = str(meta.get("name") or folder.name).lower()
        helpers = {p.relative_to(folder).as_posix(): p.read_text(encoding="utf-8", errors="replace")
                   for p in folder.rglob("*") if p.is_file() and p.name != "SKILL.md"}
        return self.propose(name, meta.get("description", ""), body, helpers,
                            triggers=meta.get("triggers") or [], tools=meta.get("tools") or [],
                            proposed_by="import")

    def delete(self, name: str) -> bool:
        folder = self.root / "installed" / name
        if not folder.exists():
            return False  # built-ins cannot be deleted, only disabled
        with self._lock:
            shutil.rmtree(folder)
            st = self._state()
            st["skills"].pop(name, None)
            self._save(st)
        return True

    def versions(self, name: str) -> list[dict]:
        e = self._state()["skills"].get(name, {})
        return list(e.get("history", []))

    def get_version(self, name: str, version: int) -> dict:
        p = self.root / "versions" / name / str(int(version)) / "SKILL.md"
        if not p.exists():
            raise SkillError("no such version")
        meta, body = parse_skill_md(p.read_text(encoding="utf-8"))
        return {"name": name, "version": int(version), "meta": meta, "body": body}

    def rollback(self, name: str, version: int) -> dict:
        snap = self.root / "versions" / name / str(int(version))
        if not snap.exists():
            raise SkillError("no such version")
        with self._lock:
            dest = self.root / "installed" / name
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(snap, dest)
            st = self._state()
            e = self._entry(st, name)
            e["history"].append({"rollback_to": int(version), "at": _now()})
            self._save(st)
        return self.load(name)

    def set_enabled(self, name: str, enabled: bool, *, bot: str | None = None) -> dict:
        if not self._dir_for(name):
            raise SkillError(f"unknown skill {name!r}")
        with self._lock:
            st = self._state()
            e = self._entry(st, name)
            if bot:
                e["bots"][bot] = bool(enabled)
            else:
                e["enabled"] = bool(enabled)
            self._save(st)
        return self._describe(name)

    # ------------------------------------------------------------ running ---
    def record_run(self, name: str, success: bool, *, note: str = "") -> dict:
        """Quality loop: three consecutive failures flag the skill for revision."""
        with self._lock:
            st = self._state()
            e = self._entry(st, name)
            e["runs"] += 1
            if success:
                e["consecutive_failures"] = 0
            else:
                e["failures"] += 1
                e["consecutive_failures"] += 1
                if e["consecutive_failures"] >= FAILURE_FLAG_THRESHOLD:
                    e["flagged"] = True
            e["last_run"] = {"at": _now(), "success": bool(success), "note": redact(note)[:300]}
            self._save(st)
            return dict(e)

    def run(self, name: str, inputs: dict | None = None) -> dict:
        """Run (or 'test run') a skill through the injected runner; records success/failure."""
        skill = self.load(name)
        try:
            result = self.runner(skill, dict(inputs or {})) or {}
            ok = bool(result.get("ok", True))
        except Exception as e:
            result, ok = {"ok": False, "error": redact(str(e))}, False
        self.record_run(name, ok, note=str(result.get("error", "")))
        return result

    def run_helper(self, name: str, helper: str, args: dict | None = None) -> dict:
        """Helper scripts run in the box only. Without an injected box executor this refuses."""
        found = self._dir_for(name)
        if not found:
            raise SkillError(f"unknown skill {name!r}")
        path = found[0] / _safe_rel(helper)
        if not path.is_file():
            raise SkillError(f"no helper {helper!r}")
        if self.box_executor is None:
            raise SkillError("helper scripts run only in the sandbox box; no box executor configured")
        return self.box_executor(name, path, dict(args or {}))


_default: SkillRegistry | None = None
_default_lock = threading.Lock()


def default_registry() -> SkillRegistry:
    global _default
    with _default_lock:
        if _default is None:
            builtin = paths.project_root() / "skills"
            _default = SkillRegistry(builtin_dir=builtin if builtin.is_dir() else None)
        return _default
