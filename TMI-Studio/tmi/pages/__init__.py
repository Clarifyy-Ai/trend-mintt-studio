"""Pages/canvases: block documents, a safe HTML renderer, an asset store and share links."""

from __future__ import annotations

import base64
import html
import secrets
import time
import uuid
from dataclasses import asdict, dataclass, field

from tmi.store.records import collection

BLOCK_TYPES = ("heading", "text", "image", "code", "list", "divider")


@dataclass
class Page:
    id: str
    title: str
    owner: str
    blocks: list = field(default_factory=list)
    version: int = 1
    updated_at: float = field(default_factory=time.time)


def _enc_asset(a: dict) -> dict:
    return {**{k: v for k, v in a.items() if k != "data"}, "data_b64": base64.b64encode(a["data"]).decode()}


def _dec_asset(d: dict) -> dict:
    d = dict(d)
    d["data"] = base64.b64decode(d.pop("data_b64", ""))
    return d


class PageStore:
    """Pages, assets, share links and history. ``persist=True`` keeps them in tmi.store tables."""

    def __init__(self, *, persist: bool = False, url: str | None = None) -> None:
        kw = {"url": url}
        self.pages: dict[str, Page] = collection("pages.page", persist, encode=asdict,
                                                 decode=lambda d: Page(**d), **kw)
        self.assets: dict[str, dict] = collection("pages.asset", persist, encode=_enc_asset,
                                                  decode=_dec_asset, **kw)
        self.shares: dict[str, str] = collection("pages.share", persist, **kw)  # token -> page id
        self.history: dict[str, list] = collection("pages.history", persist, **kw)

    def create(self, title: str, owner: str = "owner", blocks: list | None = None) -> Page:
        page = Page(id="pg_" + uuid.uuid4().hex[:12], title=title.strip() or "Untitled", owner=owner)
        for b in blocks or []:
            page.blocks.append(_block(b))
        self.pages[page.id] = page
        return page

    def get(self, page_id: str) -> Page:
        if page_id not in self.pages:
            raise KeyError(page_id)
        return self.pages[page_id]

    def update(self, page_id: str, *, title: str | None = None, blocks: list | None = None) -> Page:
        page = self.get(page_id)
        self.history.setdefault(page_id, []).append(asdict(page))
        self.history.save(page_id)
        if title is not None:
            page.title = title
        if blocks is not None:
            page.blocks = [_block(b) for b in blocks]
        page.version += 1
        page.updated_at = time.time()
        self.pages.save(page_id)
        return page

    def revert(self, page_id: str) -> Page:
        hist = self.history.get(page_id) or []
        if not hist:
            raise ValueError("no earlier version")
        prev = hist.pop()
        self.history.save(page_id)
        page = Page(**prev)
        self.pages[page_id] = page
        return page

    def delete(self, page_id: str) -> None:
        self.get(page_id)
        del self.pages[page_id]
        for t in [t for t, p in self.shares.items() if p == page_id]:
            del self.shares[t]
        self.history.pop(page_id, None)

    def add_asset(self, name: str, data: bytes, content_type: str = "application/octet-stream") -> dict:
        aid = "as_" + uuid.uuid4().hex[:12]
        self.assets[aid] = {"id": aid, "name": name, "content_type": content_type, "data": data,
                            "size": len(data)}
        return {k: v for k, v in self.assets[aid].items() if k != "data"}

    def share(self, page_id: str) -> str:
        self.get(page_id)
        token = secrets.token_urlsafe(16)
        self.shares[token] = page_id
        return token

    def unshare(self, token: str) -> None:
        self.shares.pop(token, None)

    def resolve_share(self, token: str) -> Page:
        if token not in self.shares:
            raise KeyError("share link not found")
        return self.get(self.shares[token])


def _block(b: dict) -> dict:
    kind = b.get("type", "text")
    if kind not in BLOCK_TYPES:
        raise ValueError(f"unknown block type {kind}")
    return {"id": b.get("id") or "bk_" + uuid.uuid4().hex[:8], **{k: v for k, v in b.items() if k != "id"}}


def render_html(page: Page) -> str:
    """Render to HTML. All user text is escaped; image sources are limited to local assets/https."""
    e = html.escape
    out = [f"<article><h1>{e(page.title)}</h1>"]
    for b in page.blocks:
        t = b["type"]
        if t == "heading":
            lvl = min(max(int(b.get("level", 2)), 2), 4)
            out.append(f"<h{lvl}>{e(str(b.get('text', '')))}</h{lvl}>")
        elif t == "text":
            out.append(f"<p>{e(str(b.get('text', '')))}</p>")
        elif t == "code":
            out.append(f"<pre><code>{e(str(b.get('text', '')))}</code></pre>")
        elif t == "list":
            out.append("<ul>" + "".join(f"<li>{e(str(i))}</li>" for i in b.get("items", [])) + "</ul>")
        elif t == "divider":
            out.append("<hr>")
        elif t == "image":
            src = str(b.get("src", ""))
            if not (src.startswith("https://") or src.startswith("asset:")):
                src = ""
            out.append(f'<img src="{e(src)}" alt="{e(str(b.get("alt", "")))}">')
    out.append("</article>")
    return "".join(out)


def page_dict(page: Page) -> dict:
    return asdict(page)


def create_router(store: PageStore | None = None, prefix: str = "/api/pages"):
    from fastapi import APIRouter, HTTPException
    from fastapi.responses import HTMLResponse

    store = store or PageStore()
    r = APIRouter(prefix=prefix, tags=["pages"])

    def _get(pid):
        try:
            return store.get(pid)
        except KeyError:
            raise HTTPException(404, "page not found")

    @r.get("")
    def list_pages():
        return {"pages": [page_dict(p) for p in store.pages.values()]}

    @r.post("")
    def create(body: dict):
        try:
            return page_dict(store.create(body.get("title", ""), blocks=body.get("blocks")))
        except ValueError as ex:
            raise HTTPException(422, str(ex))

    @r.get("/{pid}")
    def get(pid: str):
        return page_dict(_get(pid))

    @r.patch("/{pid}")
    def update(pid: str, body: dict):
        _get(pid)
        try:
            return page_dict(store.update(pid, title=body.get("title"), blocks=body.get("blocks")))
        except ValueError as ex:
            raise HTTPException(422, str(ex))

    @r.delete("/{pid}")
    def delete(pid: str):
        _get(pid)
        store.delete(pid)
        return {"deleted": True}

    @r.post("/{pid}/revert")
    def revert(pid: str):
        _get(pid)
        try:
            return page_dict(store.revert(pid))
        except ValueError as ex:
            raise HTTPException(409, str(ex))

    @r.get("/{pid}/html", response_class=HTMLResponse)
    def html_(pid: str):
        return render_html(_get(pid))

    @r.post("/{pid}/share")
    def share(pid: str):
        _get(pid)
        return {"token": store.share(pid)}

    @r.get("/shared/{token}", response_class=HTMLResponse)
    def shared(token: str):
        try:
            return render_html(store.resolve_share(token))
        except KeyError:
            raise HTTPException(404, "share link not found")

    r.store = store  # type: ignore[attr-defined]
    return r
