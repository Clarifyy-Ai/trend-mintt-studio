"""Agent TOOLS for document intelligence and deliverables (free, local).

Shape matches tmi/tools/*: {name, description, parameters (JSON schema), handler(ctx, args)}.
Handlers never raise for user errors; they return {"error": "..."} instead.
Reads are limited to the TMI data folder (plus ctx.allowed_roots / TMI_DOC_ALLOWED_ROOTS).
"""

from __future__ import annotations

from functools import wraps

from tmi.documents import compare as _compare
from tmi.documents import convert as _convert
from tmi.documents import creators, readers
from tmi.documents.common import BATCH_MAX_FILES, DocumentError, deliverable_path, resolve_input


def _safe(fn):
    @wraps(fn)
    def inner(ctx, args):
        try:
            return fn(ctx, args or {})
        except DocumentError as exc:
            return {"error": str(exc)}
        except (KeyError, TypeError, ValueError) as exc:
            return {"error": f"Invalid arguments: {exc}"}
    return inner


def _source(ctx, args, key="path"):
    """A path, or a deliverable id (deliverable:<id> or args['deliverable_id'])."""
    did = args.get("deliverable_id") if key == "path" else None
    raw = args.get(key)
    if isinstance(raw, str) and raw.startswith("deliverable:"):
        did = raw.split(":", 1)[1]
    if did:
        return deliverable_path(ctx, did)[0]
    return resolve_input(ctx, raw)


@_safe
def _read(ctx, args):
    paths = args.get("paths")
    full = bool(args.get("full"))
    if paths:
        if len(paths) > BATCH_MAX_FILES:
            raise DocumentError(f"Batch limit is {BATCH_MAX_FILES} files")
        results = []
        for p in paths:
            try:
                res = readers.read_document(resolve_input(ctx, p))
                results.append(res if full else readers.summarize(res))
            except DocumentError as exc:
                results.append({"path": str(p), "error": str(exc)})
        return {"batch": results, "ok": sum(1 for r in results if "error" not in r), "failed":
                sum(1 for r in results if "error" in r)}
    res = readers.read_document(_source(ctx, args))
    return res if full else readers.summarize(res, int(args.get("max_chars") or 20_000))


@_safe
def _tables(ctx, args):
    res = readers.read_document(_source(ctx, args))
    return {"name": res["name"], "kind": res["kind"], "tables": res["tables"],
            "warnings": res.get("warnings", [])}


@_safe
def _cmp(ctx, args):
    a = readers.read_document(_source(ctx, args, "path_a"))
    b = readers.read_document(_source(ctx, args, "path_b"))
    key = args.get("key_column")
    return _compare.compare_results(a, b, int(key) if key is not None else None)


def _creator(fmt):
    @_safe
    def handler(ctx, args):
        spec = args.get("spec") if isinstance(args.get("spec"), dict) else \
            {k: v for k, v in args.items() if k not in ("name",)}
        return creators.create(ctx, fmt, str(args.get("name") or ""), spec)
    return handler


@_safe
def _convert_handler(ctx, args):
    return _convert.convert(ctx, _source(ctx, args), str(args["to"]), str(args.get("name") or ""))


_PATH = {"type": "string", "description": "File path inside the TMI data folder, or 'deliverable:<id>'."}
_BLOCKS = {
    "type": "array",
    "description": "Ordered blocks: {type: heading|paragraph|bullets|table|image|page_break, text, level, items, "
                   "numbered, rows, header, path, width_in, caption}",
    "items": {"type": "object"},
}
_REPORT = {"type": "object", "properties": {
    "name": {"type": "string", "description": "Deliverable name; re-using a name creates the next version."},
    "title": {"type": "string"}, "subtitle": {"type": "string"}, "author": {"type": "string"},
    "brand": {"type": "boolean", "default": True}, "blocks": _BLOCKS,
    "markdown": {"type": "string", "description": "Alternative to blocks: Markdown (# headings, - lists, | tables |)."}},
}

TOOLS = [
    {"name": "doc_read",
     "description": "Free/local: read any file (PDF, DOCX, XLSX, PPTX, CSV, JSON, XML, HTML, MD, TXT, code, ZIP, "
                    "image/audio/video metadata). Returns text, headings, tables, metadata and warnings. Scanned "
                    "PDF pages are flagged needs_ocr (no text invented). Pass 'paths' for batch reading.",
     "parameters": {"type": "object", "properties": {
         "path": _PATH, "deliverable_id": {"type": "string"},
         "paths": {"type": "array", "items": {"type": "string"}, "maxItems": BATCH_MAX_FILES},
         "full": {"type": "boolean", "default": False, "description": "Return full text/tables, not a summary."},
         "max_chars": {"type": "integer", "default": 20000}}},
     "handler": _read},
    {"name": "doc_extract_tables",
     "description": "Free/local: extract all tables (PDF via PyMuPDF find_tables, DOCX, XLSX sheets, PPTX, CSV, "
                    "HTML, Markdown, JSON records) as rows of strings.",
     "parameters": {"type": "object", "properties": {"path": _PATH, "deliverable_id": {"type": "string"}}},
     "handler": _tables},
    {"name": "doc_compare",
     "description": "Free/local: compare two files: unified text diff with similarity score and cell-level table "
                    "diff (by position, or by key_column to detect added/removed rows).",
     "parameters": {"type": "object", "properties": {"path_a": _PATH, "path_b": _PATH,
                                                     "key_column": {"type": "integer", "minimum": 0}},
                    "required": ["path_a", "path_b"]},
     "handler": _cmp},
    {"name": "doc_create_word",
     "description": "Free/local: create a validated, versioned Word report (.docx) with headings, paragraphs, "
                    "bullets, tables and images, Trend Mintt logo in the header. Telugu supported.",
     "parameters": _REPORT, "handler": _creator("word")},
    {"name": "doc_create_excel",
     "description": "Free/local: create a validated .xlsx workbook. sheets: [{name, rows (strings starting '=' are "
                    "formulas), header, number_formats {'B': '#,##0.00' | 'C2:C9': '0%'}, column_widths, "
                    "charts: [{type: bar|column|line|pie, data: 'B1:C6', categories: 'A2:A6', title, anchor}]}].",
     "parameters": {"type": "object", "properties": {"name": {"type": "string"},
                                                     "sheets": {"type": "array", "items": {"type": "object"}}},
                    "required": ["sheets"]},
     "handler": _creator("excel")},
    {"name": "doc_create_pptx",
     "description": "Free/local: create a validated 16:9 PowerPoint deck in Trend Mintt colours (mint/lime) with "
                    "logo. slides: [{layout: content|image|chart|table|section, title, bullets, text, image, "
                    "caption, chart {type: column|bar|line|pie, categories, series [{name, values}]}, rows, notes}].",
     "parameters": {"type": "object", "properties": {
         "name": {"type": "string"}, "title": {"type": "string"}, "subtitle": {"type": "string"},
         "brand": {"type": "boolean", "default": True},
         "slides": {"type": "array", "items": {"type": "object"}}}},
     "handler": _creator("pptx")},
    {"name": "doc_create_pdf",
     "description": "Free/local: create a validated PDF report (same blocks as doc_create_word). Text is shaped "
                    "with HarfBuzz; Telugu renders with Noto Sans Telugu.",
     "parameters": _REPORT, "handler": _creator("pdf")},
    {"name": "doc_convert",
     "description": "Free/local: convert a file into a new deliverable: docx->pdf/md, md->docx/pdf, pptx->pdf/docx/md, "
                    "xlsx->csv/json/md, csv->xlsx/json/md, json->csv/xlsx, any readable file->txt/md.",
     "parameters": {"type": "object", "properties": {
         "path": _PATH, "deliverable_id": {"type": "string"},
         "to": {"type": "string", "enum": ["pdf", "docx", "md", "txt", "csv", "json", "xlsx"]},
         "name": {"type": "string"}}, "required": ["to"]},
     "handler": _convert_handler},
]

TOOL_NAMES = [t["name"] for t in TOOLS]
