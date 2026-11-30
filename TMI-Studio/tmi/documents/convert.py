"""Format conversion (pure Python, local) and Markdown parsing helpers.

Supported routes:
    docx  -> pdf, md, txt          md   -> docx, pdf, txt
    pptx  -> pdf, docx, md, txt    xlsx -> csv (one sheet), json, md
    csv   -> xlsx, json, md        json (array of objects) -> csv, xlsx
    pdf   -> txt, md (text layer; scanned pages are reported, not invented)
    html/xml/txt/code -> txt, md
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from tmi.documents import creators, readers
from tmi.documents.common import DocumentError, save_deliverable, scratch_dir

_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")


def _split_row(line: str) -> list[str]:
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|") and not line.endswith("\\|"):
        line = line[:-1]
    cells = re.split(r"(?<!\\)\|", line)
    return [c.strip().replace("\\|", "|") for c in cells]


def markdown_tables(text: str) -> list[list[list[str]]]:
    lines = text.splitlines()
    tables, i = [], 0
    while i < len(lines) - 1:
        if "|" in lines[i] and _TABLE_SEP.match(lines[i + 1]):
            rows = [_split_row(lines[i])]
            i += 2
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                rows.append(_split_row(lines[i]))
                i += 1
            tables.append(rows)
        else:
            i += 1
    return tables


def markdown_to_blocks(text: str) -> list[dict]:
    """Small, predictable Markdown subset: #-headings, -/*/1. lists, | tables |, paragraphs, ---."""
    blocks: list[dict] = []
    lines = text.splitlines()
    para: list[str] = []
    top_level = None

    def flush():
        if para:
            blocks.append({"type": "paragraph", "text": " ".join(s.strip() for s in para)})
            para.clear()

    i = 0
    while i < len(lines):
        line = lines[i]
        m = re.match(r"^(#{1,6})\s+(.*?)\s*#*\s*$", line)
        if m:
            flush()
            level = len(m.group(1))
            top_level = level if top_level is None else min(top_level, level)
            blocks.append({"type": "heading", "level": level, "text": m.group(2)})
        elif "|" in line and i + 1 < len(lines) and _TABLE_SEP.match(lines[i + 1]):
            flush()
            rows = [_split_row(line)]
            i += 2
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                rows.append(_split_row(lines[i]))
                i += 1
            blocks.append({"type": "table", "rows": rows, "header": True})
            continue
        elif re.match(r"^\s*([-*+]|\d+[.)])\s+", line):
            flush()
            numbered = bool(re.match(r"^\s*\d+[.)]", line))
            item = re.sub(r"^\s*([-*+]|\d+[.)])\s+", "", line)
            if blocks and blocks[-1]["type"] == "bullets" and blocks[-1]["numbered"] == numbered and \
                    i > 0 and re.match(r"^\s*([-*+]|\d+[.)])\s+", lines[i - 1]):
                blocks[-1]["items"].append(item)
            else:
                blocks.append({"type": "bullets", "items": [item], "numbered": numbered})
        elif re.match(r"^\s*(-{3,}|\*{3,})\s*$", line):
            flush()
            blocks.append({"type": "page_break"})
        elif not line.strip():
            flush()
        else:
            para.append(line)
        i += 1
    flush()
    # Normalise heading levels so the shallowest becomes level 1 (python-docx supports 1-9; we use 1-4).
    if top_level and top_level > 1:
        for b in blocks:
            if b["type"] == "heading":
                b["level"] = b["level"] - top_level + 1
    for b in blocks:
        if b["type"] == "heading":
            b["level"] = max(1, min(4, b["level"]))
    return blocks


def _report_from_blocks(blocks: list[dict], title: str = "") -> dict:
    # A single leading level-0/1 heading becomes the report title.
    if not title and blocks and blocks[0]["type"] == "heading" and blocks[0].get("level", 1) <= 1 and \
            sum(1 for b in blocks if b["type"] == "heading" and b.get("level", 1) <= 1) == 1:
        title, blocks = blocks[0]["text"], blocks[1:]
    clean = []
    for b in blocks:
        b = dict(b)
        b.pop("style", None)
        b.pop("name", None)
        if b["type"] == "heading":
            b["level"] = max(1, b.get("level", 1))
        if b["type"] == "image":
            if not b.get("path"):
                continue  # extracted into the private scratch folder inside the data dir
        clean.append(b)
    return {"title": title, "blocks": clean, "brand": True}


def _pptx_report(result: dict) -> dict:
    blocks = []
    for s in result["slides"]:
        blocks.append({"type": "heading", "level": 1, "text": s["title"] or f"Slide {s['slide']}"})
        lines = [line for t in s["text"] for line in t.splitlines() if line.strip()]
        if lines:
            blocks.append({"type": "bullets", "items": [re.sub(r"^[•\-\*]\s*", "", x) for x in lines]})
        for t in result["tables"]:
            if t.get("slide") == s["slide"]:
                blocks.append({"type": "table", "rows": t["rows"], "header": True})
        if s["notes"]:
            blocks.append({"type": "paragraph", "text": f"Notes: {s['notes']}"})
    return {"title": result.get("metadata", {}).get("title", ""), "blocks": blocks, "brand": True}


def _text_deliverable(ctx, name: str, text: str, ext: str) -> dict:
    def validate(p: Path) -> dict:
        ok = p.read_text(encoding="utf-8") == text
        return {"ok": ok, "chars": len(text), **({} if ok else {"error": "read-back differs"})}

    return save_deliverable(ctx, name, ext, lambda p: p.write_text(text, encoding="utf-8", newline="\n"),
                            validate, kind=ext)


def convert(ctx, source: Path, to: str, name: str = "") -> dict:
    """Convert an already path-checked file into a new deliverable of format `to`."""
    to = (to or "").lower().lstrip(".")
    to = {"word": "docx", "markdown": "md", "excel": "xlsx", "powerpoint": "pptx", "text": "txt"}.get(to, to)
    src = Path(source)
    suffix = src.suffix.lower()
    name = name or f"{src.stem}-{to}"
    work = scratch_dir(ctx)
    try:
        if suffix == ".docx" and to in ("pdf", "md", "docx"):
            blocks, meta = readers.docx_blocks(src, image_dir=work / "img")
            report = _report_from_blocks(blocks, "")
            return creators.create(ctx, {"pdf": "pdf", "md": "markdown", "docx": "word"}[to], name, report)
        if suffix in (".md", ".markdown") and to in ("docx", "pdf"):
            text, _ = readers.decode_text(src.read_bytes())
            report = _report_from_blocks(markdown_to_blocks(text))
            return creators.create(ctx, "word" if to == "docx" else "pdf", name, report)
        if suffix == ".pptx" and to in ("pdf", "docx", "md"):
            report = _pptx_report(readers.read_pptx(src))
            return creators.create(ctx, {"pdf": "pdf", "docx": "word", "md": "markdown"}[to], name, report)
        if suffix in (".xlsx", ".xlsm") and to in ("csv", "json", "md"):
            result = readers.read_xlsx(src)
            sheet = result["sheets"][0]
            rows = [["" if v is None else v for v in r] for r in sheet["values"]]
            if to == "csv":
                return creators.create_csv(ctx, name, {"rows": rows})
            if to == "json":
                head = [str(h) for h in rows[0]] if rows else []
                return creators.create_json(ctx, name, {"data": [dict(zip(head, r)) for r in rows[1:]]})
            return creators.create_markdown(ctx, name, {"title": sheet["name"], "blocks": [
                {"type": "table", "rows": [[str(v) for v in r] for r in rows]}]})
        if suffix in (".csv", ".tsv") and to in ("xlsx", "json", "md"):
            rows = readers.read_delimited(src)["tables"][0]["rows"]
            if to == "xlsx":
                return creators.create_excel(ctx, name, {"sheets": [{"name": src.stem[:31] or "Sheet1", "rows": rows}]})
            if to == "json":
                return creators.create_json(ctx, name, {"data": [dict(zip(rows[0], r)) for r in rows[1:]]})
            return creators.create_markdown(ctx, name, {"blocks": [{"type": "table", "rows": rows}]})
        if suffix == ".json" and to in ("csv", "xlsx"):
            result = readers.read_json(src)
            if not result.get("tables"):
                raise DocumentError("JSON must be an array of objects to convert to a table")
            rows = result["tables"][0]["rows"]
            if to == "csv":
                return creators.create_csv(ctx, name, {"rows": rows})
            return creators.create_excel(ctx, name, {"sheets": [{"name": "Data", "rows": rows}]})
        if to in ("txt", "md"):
            result = readers.read_document(src)
            text = result.get("text") or ""
            if result.get("needs_ocr"):
                text += f"\n\n[Pages {result.get('ocr_pages')} are scanned images and need OCR/vision.]\n"
            if not text.strip():
                raise DocumentError("No text layer to convert (file may need OCR/vision)")
            return _text_deliverable(ctx, name, text if text.endswith("\n") else text + "\n", to)
        raise DocumentError(f"Conversion {suffix or 'file'} -> {to} is not supported")
    finally:
        shutil.rmtree(work, ignore_errors=True)

