"""Skill registry. Layout under <data_dir>/skills/:

    installed/<name>/SKILL.md (+ helper files)      user/approved skills (current version)
    drafts/<name>/SKILL.md                           pending_review proposals
    versions/<name>/<n>/...                          immutable snapshots
    registry.json                                    status, enabled-per-bot, run stats
    usage.jsonl                                      usage history (every run / test / routine use)

Built-in skills are read (never written) from an optional builtin_dir such as the repo's skills/.
An owner edit of a built-in becomes a user override in installed/ (new version); deleting the
override restores the built-in.

A SKILL.md is Markdown with YAML front matter:

    name, description, version, inputs, tools, permissions, steps, validation, output_format,
    failure_recovery, examples (+ optional triggers)

inputs items: "url (url, required) — The site to audit" or {name, type, required, description}.
steps items: plain text; "(needs approval)" marks a step that must pause for the owner.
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
MAX_SKILL_MD_BYTES = 256 * 1024

# box_executor(skill_name, helper_path, args) -> dict. Must run in the sandbox box.
BoxExecutor = Callable[[str, Path, dict], dict]
# runner(skill: dict, inputs: dict) -> dict  (an LLM/agent run that follows the skill body)
SkillRunner = Callable[[dict, dict], dict]


class SkillError(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _int_version(v) -> int:
    try:
        return int(str(v).split(".")[0])
    except (TypeError, ValueError):
        return 0


# ----------------------------------------------------------------- parsing ---
def _scalar(v: str):
    v = v.strip()
    if v.startswith("{") or (v.startswith("[") and v.endswith("]") and ('"' in v or "{" in v)):
        try:
            return json.loads(v)  # JSON flow values (also valid YAML)
        except ValueError:
            pass
    if v.startswith("[") and v.endswith("]"):
        return [x.strip().strip("'\"") for x in v[1:-1].split(",") if x.strip()]
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
        return v[1:-1]
    return v


def _split_front_matter(text: str) -> tuple[str | None, str]:
    text = (text or "").lstrip("﻿")
    if not text.startswith("---"):
        return None, text.strip()
    end = text.find("\n---", 3)
    if end < 0:
        raise SkillError("unterminated front-matter")
    return text[3:end], text[end + 4:].lstrip("\r\n").strip()


def _parse_simple(block: str) -> dict:
    """Dependency-free subset: key: value, [a, b] / JSON flow lists, '- item' lists."""
    meta: dict = {}
    current = None
    for line in block.splitlines():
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
    return meta


def parse_skill_md(text: str, *, simple: bool = False) -> tuple[dict, str]:
    """Parse '---' YAML front matter and the Markdown body. Uses PyYAML (safe_load) when it is
    installed and the block is valid YAML; otherwise (or with simple=True) a small subset parser."""
    block, body = _split_front_matter(text)
    if block is None:
        return {}, body
    if not simple:
        try:
            import yaml  # type: ignore
            meta = yaml.safe_load(block)
            if isinstance(meta, dict):
                return {str(k): v for k, v in meta.items()}, body
        except ImportError:
            pass
        except Exception:  # noqa: BLE001 - lenient: fall back to the simple parser
            pass
    return _parse_simple(block), body


def _simple_value(v) -> str:
    if isinstance(v, dict) or (isinstance(v, list) and any(isinstance(x, (dict, list)) for x in v)):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, list):
        return f"[{', '.join(str(x) for x in v)}]"
    return str(v)


def render_skill_md(meta: dict, body: str) -> str:
    try:
        import yaml  # type: ignore
        block = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True, width=1000).rstrip("\n")
    except ImportError:
        block = "\n".join(f"{k}: {_simple_value(v)}" for k, v in meta.items())
    return "\n".join(["---", block, "---", "", (body or "").strip(), ""])


# ------------------------------------------------------------ skill schema ---
SCHEMA_FIELDS = ("name", "description", "version", "inputs", "tools", "permissions", "steps", "validation",
                 "output_format", "failure_recovery", "examples")
PERMISSIONS = {
    "read_files", "write_files", "network", "browser", "desktop", "terminal", "code_write", "database_read",
    "database_write", "email_draft", "email_send", "youtube_upload", "publish", "paid_api", "media_render",
    "memory",
}
# Permissions whose actions are irreversible or cost money: always owner-approved at run time.
APPROVAL_PERMISSIONS = {"email_send", "youtube_upload", "publish", "paid_api", "database_write", "desktop",
                        "terminal", "code_write"}
INPUT_TYPES = {"string", "text", "url", "path", "file", "folder", "number", "integer", "boolean", "list", "date",
               "email", "json", "choice"}
_INPUT_RE = re.compile(r"^\s*([A-Za-z_][\w-]*)\s*(?:\(([^)]*)\))?\s*(?:(?:—|–|-{1,2})\s*(.*))?$")
_APPROVAL_MARK = re.compile(r"\(needs approval\)", re.IGNORECASE)


def _as_list(v) -> list:
    if v is None or v == "":
        return []
    return v if isinstance(v, list) else [v]


def normalize_input(item) -> dict:
    if isinstance(item, dict):
        if len(item) == 1 and "name" not in item:  # YAML "- url (url, required): desc"
            (k, desc), = item.items()
            return normalize_input(f"{k} — {desc}" if desc else str(k))
        out = {"name": str(item.get("name", "")), "type": str(item.get("type", "string")),
               "required": bool(item.get("required", False)), "description": str(item.get("description", ""))}
        if "default" in item:
            out["default"] = item["default"]
        return out
    m = _INPUT_RE.match(str(item))
    if not m:
        return {"name": "", "type": "string", "required": False, "description": str(item)}
    flags = [f.strip().lower() for f in (m.group(2) or "").split(",") if f.strip()]
    typ = next((f for f in flags if f in INPUT_TYPES), "string")
    return {"name": m.group(1), "type": typ, "required": "required" in flags,
            "description": (m.group(3) or "").strip()}


def normalize_step(item, n: int) -> dict:
    if isinstance(item, dict):
        text = str(item.get("text") or item.get("do") or item.get("step") or "")
        return {"n": n, "text": text, "tool": str(item.get("tool") or ""),
                "needs_approval": bool(item.get("approval") or item.get("needs_approval") or _APPROVAL_MARK.search(text))}
    text = str(item)
    return {"n": n, "text": text, "tool": "", "needs_approval": bool(_APPROVAL_MARK.search(text))}


def skill_spec(meta: dict) -> dict:
    """Structured view of the front matter (inputs/steps as dicts) for planning and prompts."""
    return {
        "name": str(meta.get("name", "")), "description": str(meta.get("description", "")),
        "version": meta.get("version", 1),
        "inputs": [normalize_input(i) for i in _as_list(meta.get("inputs"))],
        "tools": [str(t) for t in _as_list(meta.get("tools"))],
        "permissions": [str(p) for p in _as_list(meta.get("permissions"))],
        "steps": [normalize_step(s, i + 1) for i, s in enumerate(_as_list(meta.get("steps")))],
        "validation": [str(v) for v in _as_list(meta.get("validation"))],
        "output_format": meta.get("output_format", ""),
        "failure_recovery": [str(v) for v in _as_list(meta.get("failure_recovery"))],
        "examples": [v if isinstance(v, str) else json.dumps(v, ensure_ascii=False) for v in _as_list(meta.get("examples"))],
        "triggers": [str(t) for t in _as_list(meta.get("triggers"))],
    }


def validate_skill(meta: dict, body: str = "", *, strict: bool = True) -> list[str]:
    """Return a list of problems (empty = valid). strict requires every schema field and a body."""
    errs: list[str] = []
    if not NAME_RE.match(str(meta.get("name") or "")):
        errs.append("name must be lowercase letters, digits, - or _ (max 64)")
    if not str(meta.get("description") or "").strip():
        errs.append("description is required")
    if strict:
        for f in SCHEMA_FIELDS[2:]:
            if meta.get(f) in (None, "", []):
                errs.append(f"{f} is required")
    v = meta.get("version")
    if v is not None and not re.fullmatch(r"\d+(\.\d+){0,2}", str(v)):
        errs.append("version must be a number like 1 or 1.2.0")
    spec = skill_spec(meta)
    names = set()
    for i in spec["inputs"]:
        if not i["name"]:
            errs.append("every input needs a name")
        elif i["name"] in names:
            errs.append(f"duplicate input {i['name']!r}")
        names.add(i["name"])
        if i["type"] not in INPUT_TYPES:
            errs.append(f"input {i['name']!r} has unknown type {i['type']!r}")
    bad = [p for p in spec["permissions"] if p not in PERMISSIONS]
    if bad:
        errs.append(f"unknown permissions {bad}")
    if any(not s["text"].strip() for s in spec["steps"]):
        errs.append("steps must not be empty")
    if strict and not (body or "").strip():
        errs.append("body (Markdown instructions) is required")
    return errs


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
                "permissions": meta.get("permissions", []) or [],
                "inputs": [normalize_input(i) for i in _as_list(meta.get("inputs"))],
                "overrides_builtin": source == "user" and bool(
                    self.builtin_dir and (self.builtin_dir / name / "SKILL.md").exists()),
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
        d.update({"meta": meta, "body": body, "spec": skill_spec({**meta, "name": name})})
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
                proposed_by: str = "agent", extra_meta: dict | None = None) -> dict:
        """skills.propose: create a pending_review draft card. Nothing becomes active until approved."""
        if not NAME_RE.match(name or ""):
            raise SkillError("name must be lowercase letters, digits, - or _")
        if not (description or "").strip() or not (body or "").strip():
            raise SkillError("description and body are required")
        cur = self._dir_for(name)
        meta = {"name": name, "description": redact(description.strip()), "triggers": triggers or [],
                "tools": tools or []}
        for k, v in (extra_meta or {}).items():
            if k not in ("name", "description", "triggers", "tools") and v not in (None, "", []):
                meta[k] = json.loads(redact(json.dumps(v, ensure_ascii=False, default=str)))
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
                "current_skill_md": current, "is_update": current is not None,
                "problems": validate_skill(meta, body, strict=False), **info}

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
            cur_v = 0
            cur = self._dir_for(name)
            if cur:
                cur_meta, _ = parse_skill_md((cur[0] / "SKILL.md").read_text(encoding="utf-8"))
                cur_v = _int_version(cur_meta.get("version"))
            e["version"] = max(int(e.get("version", 0)), cur_v) + 1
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
                            proposed_by="import", extra_meta=meta)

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

    # ------------------------------------------------------------ manager ---
    def validate_md(self, text: str, *, strict: bool = False) -> dict:
        if len((text or "").encode("utf-8")) > MAX_SKILL_MD_BYTES:
            return {"ok": False, "errors": ["SKILL.md is too large"], "warnings": []}
        try:
            meta, body = parse_skill_md(text)
        except SkillError as e:
            return {"ok": False, "errors": [str(e)], "warnings": []}
        errs = validate_skill(meta, body, strict=strict)
        warn = [] if strict else [f"{f} is missing" for f in SCHEMA_FIELDS if meta.get(f) in (None, "", [])]
        return {"ok": not errs, "errors": errs, "warnings": warn, "meta": meta}

    def create_md(self, text: str, *, install: bool = True, proposed_by: str = "owner") -> dict:
        """From Markdown: install=True (owner create) installs a new version; False makes a draft."""
        if len((text or "").encode("utf-8")) > MAX_SKILL_MD_BYTES:
            raise SkillError("SKILL.md is too large")
        meta, body = parse_skill_md(text)
        errs = validate_skill(meta, body, strict=False)
        if errs:
            raise SkillError("; ".join(errs))
        name = str(meta["name"])
        self.propose(name, str(meta["description"]), body, None, triggers=meta.get("triggers") or [],
                     tools=meta.get("tools") or [], proposed_by=proposed_by, extra_meta=meta)
        return self.approve(name, reviewer="owner") if install else self.get_draft(name)

    def import_md(self, text: str, *, install: bool = False) -> dict:
        """Import a SKILL.md: a draft for review by default (install=True installs it directly)."""
        return self.create_md(text, install=install, proposed_by="owner" if install else "import")

    def export_md(self, name: str) -> str:
        found = self._dir_for(name)
        if not found:
            raise SkillError(f"unknown skill {name!r}")
        return (found[0] / "SKILL.md").read_text(encoding="utf-8")

    def edit(self, name: str, *, markdown: str | None = None, description: str | None = None,
             body: str | None = None, meta: dict | None = None, editor: str = "owner") -> dict:
        """Owner edit: saved as a new immutable version (a built-in gets a user override)."""
        cur = self.load(name)
        if markdown is not None:
            new_meta, new_body = parse_skill_md(markdown)
            if new_meta.get("name") not in (None, name):
                raise SkillError("the name cannot change in an edit; create a new skill instead")
        else:
            new_meta, new_body = dict(cur["meta"]), cur["body"]
            new_meta.update(meta or {})
            if description is not None:
                new_meta["description"] = description
            if body is not None:
                new_body = body
        new_meta["name"] = name
        errs = validate_skill(new_meta, new_body, strict=False)
        if errs:
            raise SkillError("; ".join(errs))
        folder = self._dir_for(name)[0]
        helpers = {p.relative_to(folder).as_posix(): p.read_text(encoding="utf-8", errors="replace")
                   for p in folder.rglob("*") if p.is_file() and p.name != "SKILL.md"}
        self.propose(name, str(new_meta["description"]), new_body, helpers, triggers=new_meta.get("triggers") or [],
                     tools=new_meta.get("tools") or [], proposed_by=editor, extra_meta=new_meta)
        return self.approve(name, reviewer=editor)

    def plan(self, name: str, inputs: dict | None = None) -> dict:
        """Dry run ("test"): check inputs and lay out steps, tools, permissions and approval
        points. Nothing is executed and nothing is spent."""
        skill = self.load(name)
        spec = skill["spec"]
        inputs = dict(inputs or {})
        missing = [i["name"] for i in spec["inputs"] if i["required"] and i["name"] not in inputs]
        unknown = [k for k in inputs if k not in {i["name"] for i in spec["inputs"]}]
        approval_perms = sorted(set(spec["permissions"]) & APPROVAL_PERMISSIONS)
        errors = validate_skill({**skill["meta"], "name": name}, skill["body"], strict=False)
        result = {"skill": name, "version": skill["version"], "dry_run": True, "would_execute": False,
                  "ok": not missing and not errors, "errors": errors, "missing_inputs": missing,
                  "unknown_inputs": unknown, "enabled": self.is_enabled(name), "steps": spec["steps"],
                  "tools": spec["tools"], "permissions": spec["permissions"],
                  "approval_required": bool(approval_perms or any(s["needs_approval"] for s in spec["steps"])),
                  "approval_permissions": approval_perms,
                  "cost": ("may use paid APIs (needs owner approval and a budget)" if "paid_api" in spec["permissions"]
                           else "free (local tools and models only)"),
                  "validation": spec["validation"], "output_format": spec["output_format"],
                  "failure_recovery": spec["failure_recovery"], "prompt_preview": self.render_prompt(name, inputs)[:1500]}
        self._append_usage({"at": _now(), "skill": name, "version": skill["version"], "ok": result["ok"],
                            "source": "test", "note": "dry run", "run_ref": ""})
        return result

    def render_prompt(self, name: str, inputs: dict | None = None) -> str:
        """Instructions for an agent run that follows this skill."""
        skill = self.load(name)
        spec = skill["spec"]
        lines = [f"Follow the skill '{name}' (version {skill['version']}): {spec['description']}",
                 "", "Inputs:", json.dumps(inputs or {}, ensure_ascii=False, default=str)[:4000]]
        if spec["steps"]:
            lines += ["", "Steps:"] + [f"{s['n']}. {s['text']}" for s in spec["steps"]]
        if spec["output_format"]:
            lines += ["", f"Output format: {spec['output_format']}"]
        if spec["validation"]:
            lines += ["", "Before finishing, check:"] + [f"- {v}" for v in spec["validation"]]
        if spec["failure_recovery"]:
            lines += ["", "If something fails:"] + [f"- {v}" for v in spec["failure_recovery"]]
        lines += ["", "Rules: steps marked (needs approval) and anything that sends, publishes, uploads, pays, "
                  "deletes or changes data must pause for the owner's approval. Never use paid APIs unless "
                  "the run budget allows it.", "", skill["body"]]
        return "\n".join(lines)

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

    def _append_usage(self, rec: dict) -> None:
        path = self.root / "usage.jsonl"
        with self._lock:
            with path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
            try:
                if path.stat().st_size > 2 * 1024 * 1024:  # keep the newest half
                    lines = path.read_text(encoding="utf-8").splitlines()
                    path.write_text("\n".join(lines[len(lines) // 2:]) + "\n", encoding="utf-8")
            except OSError:
                pass

    def record_usage(self, name: str, success: bool, *, source: str = "manual", note: str = "",
                     run_ref: str = "") -> dict:
        """Usage history + quality loop for a real run (manual, routine, agent...)."""
        e = self.record_run(name, success, note=note)
        d = self._describe(name) if self._dir_for(name) else None
        self._append_usage({"at": _now(), "skill": name, "version": d["version"] if d else None,
                            "ok": bool(success), "source": source, "note": redact(note)[:300],
                            "run_ref": str(run_ref)[:80]})
        return e

    def usage(self, name: str | None = None, *, limit: int = 50) -> list[dict]:
        try:
            lines = (self.root / "usage.jsonl").read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        out = []
        for line in reversed(lines):
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if name is None or rec.get("skill") == name:
                out.append(rec)
                if len(out) >= limit:
                    break
        return out

    def run(self, name: str, inputs: dict | None = None, *, source: str = "manual") -> dict:
        """Run (execute) a skill through the injected runner; records success/failure + usage."""
        skill = self.load(name)  # disabled skills are hidden from agents but the owner may still run them
        missing = [i["name"] for i in skill["spec"]["inputs"] if i["required"] and i["name"] not in (inputs or {})]
        if missing:
            raise SkillError(f"missing required inputs: {', '.join(missing)}")
        try:
            result = self.runner(skill, dict(inputs or {})) or {}
            ok = bool(result.get("ok", True))
        except Exception as e:  # noqa: BLE001
            result, ok = {"ok": False, "error": redact(str(e))}, False
        self.record_usage(name, ok, source=source, note=str(result.get("error", "")))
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

    def from_workflow(self, name: str, description: str, steps: list, *, approved: bool, success: bool,
                      inputs: list | None = None, tools: list | None = None, permissions: list | None = None,
                      output_format: str = "", source_run: str = "", proposed_by: str = "agent") -> dict:
        """Save a workflow that succeeded AND was approved by the owner as a draft skill (review-gated)."""
        if not (success and approved):
            raise SkillError("only a successful, owner-approved workflow can be saved as a skill")
        norm = []
        for s in steps or []:
            if isinstance(s, str) and s.strip():
                norm.append(s.strip())
            elif isinstance(s, dict) and (s.get("text") or s.get("tool")):
                text = s.get("text") or f"Use {s['tool']} with {json.dumps(s.get('args') or {}, ensure_ascii=False)[:200]}"
                item = {"text": text}
                if s.get("tool"):
                    item["tool"] = s["tool"]
                if s.get("needs_approval") or s.get("approval") or s.get("irreversible"):
                    item["approval"] = True
                norm.append(item)
        if not norm:
            raise SkillError("the workflow has no steps")
        tool_names = tools or sorted({s["tool"] for s in norm if isinstance(s, dict) and s.get("tool")})
        bad = [p for p in (permissions or []) if p not in PERMISSIONS]
        if bad:
            raise SkillError(f"unknown permissions {bad}")
        meta = {"version": 1, "inputs": inputs or [], "permissions": permissions or [], "steps": norm,
                "validation": ["The result matches what the original approved run produced"],
                "output_format": output_format or "Same as the original run",
                "failure_recovery": ["Stop and ask the owner if a step fails"],
                "examples": [f"Recorded from run {source_run}" if source_run else "Recorded from an approved run"],
                "source_run": source_run}
        body = f"# {name}\n\nSaved from a successful, owner-approved workflow. Review the steps before approving.\n"
        return self.propose(name, description, body, None, tools=tool_names, proposed_by=proposed_by,
                            extra_meta=meta)


_default: SkillRegistry | None = None
_default_lock = threading.Lock()


def builtin_skills_dir() -> Path | None:
    p = paths.project_root() / "skills"
    return p if p.is_dir() else None


def default_registry() -> SkillRegistry:
    global _default
    with _default_lock:
        if _default is None:
            _default = SkillRegistry(builtin_dir=builtin_skills_dir())
        return _default
