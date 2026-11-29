"""Sandbox box: manager interface, shell sessions and a file API.

The default backend is a mock: commands are never executed on the host. A real Docker/WSL backend
can implement the BoxBackend protocol later. File access is confined to the box root.
"""

from __future__ import annotations

import shlex
import uuid
from pathlib import Path, PurePosixPath
from typing import Protocol

from pydantic import BaseModel


class CommandIn(BaseModel):
    command: str = ""


class FileIn(BaseModel):
    path: str
    text: str = ""


class BoxBackend(Protocol):
    name: str

    def run(self, box_id: str, command: str, cwd: str) -> dict: ...


class MockBoxBackend:
    """Echo-style backend; records commands, executes nothing."""
    name = "mock"

    def __init__(self) -> None:
        self.log: list[tuple[str, str]] = []

    def run(self, box_id: str, command: str, cwd: str) -> dict:
        self.log.append((box_id, command))
        argv = shlex.split(command) if command.strip() else []
        if argv[:1] == ["echo"]:
            return {"exit_code": 0, "stdout": " ".join(argv[1:]) + "\n", "stderr": "", "mock": True}
        if argv[:1] == ["pwd"]:
            return {"exit_code": 0, "stdout": cwd + "\n", "stderr": "", "mock": True}
        return {"exit_code": 0, "stdout": f"[mock box] would run: {command}\n", "stderr": "", "mock": True}


class Box:
    def __init__(self, box_id: str, root: Path, backend: BoxBackend) -> None:
        self.id, self.root, self.backend = box_id, root, backend
        self.root.mkdir(parents=True, exist_ok=True)
        self.status = "running"
        self.sessions: dict[str, dict] = {}

    def _path(self, rel: str) -> Path:
        p = PurePosixPath("/" + rel.replace("\\", "/").lstrip("/"))
        if ".." in p.parts:
            raise PermissionError("path escapes the box")
        full = (self.root / str(p).lstrip("/")).resolve()
        if not str(full).startswith(str(self.root.resolve())):
            raise PermissionError("path escapes the box")
        return full

    def write_file(self, rel: str, text: str) -> dict:
        p = self._path(rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return {"path": rel, "size": p.stat().st_size}

    def read_file(self, rel: str) -> str:
        return self._path(rel).read_text(encoding="utf-8")

    def list_files(self, rel: str = "") -> list[str]:
        base = self._path(rel)
        if not base.exists():
            return []
        return sorted(str(p.relative_to(self.root)).replace("\\", "/") for p in base.rglob("*") if p.is_file())

    def open_session(self) -> str:
        sid = "sh_" + uuid.uuid4().hex[:10]
        self.sessions[sid] = {"cwd": "/workspace", "history": []}
        return sid

    def run(self, session_id: str, command: str) -> dict:
        if self.status != "running":
            raise RuntimeError("box is stopped")
        s = self.sessions[session_id]
        res = self.backend.run(self.id, command, s["cwd"])
        s["history"].append({"command": command, "exit_code": res["exit_code"]})
        return res


class BoxManager:
    def __init__(self, base_dir: Path, backend: BoxBackend | None = None) -> None:
        self.base_dir = Path(base_dir)
        self.backend = backend or MockBoxBackend()
        self.boxes: dict[str, Box] = {}

    def create(self, owner: str = "owner") -> Box:
        bid = "box_" + uuid.uuid4().hex[:10]
        box = Box(bid, self.base_dir / bid, self.backend)
        self.boxes[bid] = box
        return box

    def get(self, box_id: str) -> Box:
        if box_id not in self.boxes:
            raise KeyError(box_id)
        return self.boxes[box_id]

    def stop(self, box_id: str) -> None:
        self.get(box_id).status = "stopped"

    def start(self, box_id: str) -> None:
        self.get(box_id).status = "running"


def create_router(manager: BoxManager, prefix: str = "/api/box"):
    from fastapi import APIRouter, HTTPException

    r = APIRouter(prefix=prefix, tags=["box"])

    def _box(bid):
        try:
            return manager.get(bid)
        except KeyError:
            raise HTTPException(404, "box not found")

    def _view(b: Box) -> dict:
        return {"id": b.id, "status": b.status, "backend": manager.backend.name,
                "sessions": list(b.sessions)}

    @r.post("")
    def create():
        return _view(manager.create())

    @r.get("")
    def list_():
        return {"boxes": [_view(b) for b in manager.boxes.values()]}

    @r.get("/{bid}")
    def get(bid: str):
        return _view(_box(bid))

    @r.post("/{bid}/sessions")
    def session(bid: str):
        return {"session_id": _box(bid).open_session()}

    @r.post("/{bid}/sessions/{sid}/run")
    def run(bid: str, sid: str, body: CommandIn):
        b = _box(bid)
        if sid not in b.sessions:
            raise HTTPException(404, "session not found")
        try:
            return b.run(sid, body.command)
        except RuntimeError as ex:
            raise HTTPException(409, str(ex))

    @r.get("/{bid}/files")
    def files(bid: str, path: str = ""):
        try:
            return {"files": _box(bid).list_files(path)}
        except PermissionError as ex:
            raise HTTPException(400, str(ex))

    @r.put("/{bid}/files")
    def write(bid: str, body: FileIn):
        try:
            return _box(bid).write_file(body.path, body.text)
        except PermissionError as ex:
            raise HTTPException(400, str(ex))

    @r.get("/{bid}/file")
    def read(bid: str, path: str):
        try:
            return {"path": path, "text": _box(bid).read_file(path)}
        except PermissionError as ex:
            raise HTTPException(400, str(ex))
        except FileNotFoundError:
            raise HTTPException(404, "file not found")

    @r.post("/{bid}/stop")
    def stop(bid: str):
        _box(bid)
        manager.stop(bid)
        return {"status": "stopped"}

    return r
