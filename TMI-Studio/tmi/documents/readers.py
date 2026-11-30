"""Read / extract any supported file into a uniform dict.

Result shape (keys present when relevant):
    {kind, name, size, text, truncated, metadata, tables: [{source, rows}], headings,
     pages / sheets / slides, needs_ocr, warnings}
Scanned PDF pages are reported as needing OCR/vision; no text is invented for them.
"""

from __future__ import annotations

import csv
import io
import json
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path

from tmi.documents.common import (MAX_PDF_TABLE_PAGES, MAX_SHEET_ROWS, MAX_TABLE_ROWS, MAX_TEXT_CHARS,
                                  DocumentError, check_file_size, sha256)
from tmi.documents import archive

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
AUDIO_EXT = {".mp3", ".wav", ".aac", ".m4a", ".flac", ".ogg", ".opus"}
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v"}
CODE_EXT = {".py": "python", ".js": "javascript", ".ts": "typescript", ".tsx": "typescript", ".jsx": "javascript",
            ".java": "java", ".c": "c", ".h": "c", ".cpp": "cpp", ".cs": "csharp", ".go": "go", ".rs": "rust",
            ".rb": "ruby", ".php": "php", ".sh": "shell", ".ps1": "powershell", ".bat": "batch", ".sql": "sql",
            ".css": "css", ".yaml": "yaml", ".yml": "yaml", ".toml": "toml", ".ini": "ini", ".kt": "kotlin",
            ".swift": "swift"}
TEXT_EXT = {".txt", ".log", ".md", ".markdown", ".rst"}
SUPPORTED = ({".pdf", ".docx", ".xlsx", ".xlsm", ".pptx", ".csv", ".tsv", ".json", ".xml", ".html", ".htm", ".zip"}
             | IMAGE_EXT | AUDIO_EXT | VIDEO_EXT | set(CODE_EXT) | TEXT_EXT)


def _clip(text: str, limit: int = MAX_TEXT_CHARS) -> tuple[str, bool]:
    return (text, False) if len(text) <= limit else (text[:limit], True)


def _cell(value) -> str:
    if value is None:
        return ""
    return str(value).replace("\x0b", " ").strip()


def decode_text(raw: bytes) -> tuple[str, str]:
    encodings = ("utf-16", "utf-8-sig") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig",)
    for enc in encodings:
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            pass
    return raw.decode("cp1252", errors="replace"), "cp1252"


# ---- PDF ---------------------------------------------------------------------------
def read_pdf(path: Path, *, tables: bool = True) -> dict:
    import pymupdf

    try:
        doc = pymupdf.open(path)
    except Exception as exc:  # noqa: BLE001 - PyMuPDF raises several types for corrupt files
        raise DocumentError(f"Cannot open PDF: {exc}") from None
    with doc:
        if doc.needs_pass:
            return {"kind": "pdf", "encrypted": True, "pages": doc.page_count, "text": "",
                    "warnings": ["PDF is password-protected; it was not opened"]}
        meta = {k: v for k, v in (doc.metadata or {}).items() if v}
        pages, parts, found, ocr_pages = [], [], [], []
        for page in doc:
            text = page.get_text("text").replace("\x0b", "")
            chars = len(text.strip())
            images = page.get_images(full=True)
            img_area = 0.0
            for img in images:
                for rect in page.get_image_rects(img[0]):
                    img_area += abs(rect)
            coverage = img_area / max(abs(page.rect), 1)
            scanned = chars < 25 and (coverage > 0.3 or bool(images))
            if scanned:
                ocr_pages.append(page.number + 1)
            pages.append({"page": page.number + 1, "chars": chars, "images": len(images),
                          "image_coverage": round(min(coverage, 1.0), 2), "needs_ocr": scanned})
            parts.append(text)
            if tables and page.number < MAX_PDF_TABLE_PAGES and chars:
                try:
                    for t in page.find_tables().tables:
                        rows = [[_cell(c) for c in row] for row in t.extract()[:MAX_TABLE_ROWS]]
                        if rows:
                            found.append({"source": f"page {page.number + 1}", "page": page.number + 1, "rows": rows})
                except Exception:  # noqa: BLE001 - table detection is best effort
                    pass
        text, truncated = _clip("\n".join(parts))
        warnings = []
        if ocr_pages:
            warnings.append(f"Pages {ocr_pages} look scanned (image only, no text layer): needs OCR/vision; "
                            "no text was extracted for them")
        if tables and doc.page_count > MAX_PDF_TABLE_PAGES:
            warnings.append(f"Tables were scanned on the first {MAX_PDF_TABLE_PAGES} pages only")
        return {"kind": "pdf", "pages": doc.page_count, "metadata": meta, "text": text, "truncated": truncated,
                "page_info": pages, "tables": found, "needs_ocr": bool(ocr_pages), "ocr_pages": ocr_pages,
                "warnings": warnings}


# ---- DOCX --------------------------------------------------------------------------
def docx_blocks(path: Path, image_dir: Path | None = None) -> tuple[list[dict], dict]:
    """Ordered blocks (heading/paragraph/bullets/table/image) from a .docx, plus core metadata."""
    import docx
    from docx.oxml.ns import qn

    document = docx.Document(str(path))
    blocks: list[dict] = []
    body = document.element.body
    img_n = 0
    for child in body.iterchildren():
        if child.tag == qn("w:p"):
            from docx.text.paragraph import Paragraph
            para = Paragraph(child, document)
            style = (para.style.name if para.style is not None else "") or ""
            text = para.text
            for blip in child.iter(qn("a:blip")):
                rid = blip.get(qn("r:embed"))
                part = document.part.related_parts.get(rid) if rid else None
                if part is None:
                    continue
                img_n += 1
                block = {"type": "image", "name": Path(part.partname).name}
                if image_dir is not None:
                    image_dir.mkdir(parents=True, exist_ok=True)
                    out = image_dir / f"img{img_n}{Path(part.partname).suffix}"
                    out.write_bytes(part.blob)
                    block["path"] = str(out)
                blocks.append(block)
            if not text.strip():
                continue
            m = re.match(r"Heading (\d)", style)
            if style == "Title":
                blocks.append({"type": "heading", "level": 0, "text": text})
            elif m:
                blocks.append({"type": "heading", "level": int(m.group(1)), "text": text})
            elif style.startswith("List"):
                if blocks and blocks[-1]["type"] == "bullets" and blocks[-1].get("style") == style:
                    blocks[-1]["items"].append(text)
                else:
                    blocks.append({"type": "bullets", "items": [text], "style": style,
                                   "numbered": "Number" in style})
            else:
                blocks.append({"type": "paragraph", "text": text})
        elif child.tag == qn("w:tbl"):
            from docx.table import Table
            table = Table(child, document)
            rows = [[_cell(c.text) for c in row.cells] for row in table.rows][:MAX_TABLE_ROWS]
            blocks.append({"type": "table", "rows": rows, "header": True})
    cp = document.core_properties
    meta = {k: str(getattr(cp, k)) for k in ("title", "author", "subject", "created", "modified")
            if getattr(cp, k, None)}
    meta["images"] = img_n
    return blocks, meta


def read_docx(path: Path) -> dict:
    try:
        blocks, meta = docx_blocks(path)
    except Exception as exc:  # noqa: BLE001
        raise DocumentError(f"Cannot open DOCX: {exc}") from None
    lines, tables, headings = [], [], []
    for b in blocks:
        if b["type"] == "heading":
            headings.append({"level": b["level"], "text": b["text"]})
            lines.append(b["text"])
        elif b["type"] == "paragraph":
            lines.append(b["text"])
        elif b["type"] == "bullets":
            lines.extend(f"- {i}" for i in b["items"])
        elif b["type"] == "table":
            tables.append({"source": f"table {len(tables) + 1}", "rows": b["rows"]})
            lines.extend("\t".join(r) for r in b["rows"])
    text, truncated = _clip("\n".join(lines))
    return {"kind": "docx", "metadata": meta, "headings": headings, "text": text, "truncated": truncated,
            "tables": tables, "paragraphs": sum(1 for b in blocks if b["type"] in ("paragraph", "heading")),
            "warnings": []}


# ---- XLSX --------------------------------------------------------------------------
def read_xlsx(path: Path) -> dict:
    import openpyxl

    try:
        wb_f = openpyxl.load_workbook(path, data_only=False)
        wb_v = openpyxl.load_workbook(path, data_only=True)
    except Exception as exc:  # noqa: BLE001
        raise DocumentError(f"Cannot open workbook: {exc}") from None
    sheets, tables, text_lines, warnings = [], [], [], []
    uncached = 0
    for ws in wb_f.worksheets:
        wv = wb_v[ws.title]
        rows, formulas = [], []
        for r_idx, (row_f, row_v) in enumerate(zip(ws.iter_rows(), wv.iter_rows())):
            if r_idx >= MAX_SHEET_ROWS:
                warnings.append(f"Sheet {ws.title!r}: only the first {MAX_SHEET_ROWS} rows returned")
                break
            out = []
            for cf, cv in zip(row_f, row_v):
                if isinstance(cf.value, str) and cf.value.startswith("="):
                    formulas.append({"cell": cf.coordinate, "formula": cf.value, "cached_value": cv.value})
                    if cv.value is None:
                        uncached += 1
                    out.append(cv.value if cv.value is not None else cf.value)
                else:
                    out.append(cf.value)
            rows.append(out)
        while rows and all(v is None for v in rows[-1]):
            rows.pop()
        str_rows = [[_cell(v) for v in r] for r in rows]
        sheets.append({"name": ws.title, "rows": ws.max_row, "columns": ws.max_column,
                       "dimensions": ws.dimensions, "formulas": formulas[:500], "formula_count": len(formulas),
                       "charts": len(getattr(ws, "_charts", [])), "merged": [str(m) for m in ws.merged_cells.ranges][:100],
                       "values": rows[:MAX_TABLE_ROWS]})
        tables.append({"source": f"sheet {ws.title}", "sheet": ws.title, "rows": str_rows[:MAX_TABLE_ROWS]})
        text_lines.append(f"# {ws.title}")
        text_lines.extend("\t".join(r) for r in str_rows)
    if uncached:
        warnings.append(f"{uncached} formula cells have no cached value (file never recalculated in Excel); "
                        "formula text is returned instead")
    text, truncated = _clip("\n".join(text_lines))
    props = wb_f.properties
    meta = {k: str(getattr(props, k)) for k in ("title", "creator", "created", "modified") if getattr(props, k, None)}
    return {"kind": "xlsx", "metadata": meta, "sheets": sheets, "sheet_names": wb_f.sheetnames, "tables": tables,
            "text": text, "truncated": truncated, "warnings": warnings}


# ---- PPTX --------------------------------------------------------------------------
def read_pptx(path: Path) -> dict:
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    try:
        prs = Presentation(str(path))
    except Exception as exc:  # noqa: BLE001
        raise DocumentError(f"Cannot open PPTX: {exc}") from None
    slides, tables, lines = [], [], []
    for idx, slide in enumerate(prs.slides, start=1):
        title = slide.shapes.title.text if slide.shapes.title is not None and slide.shapes.title.has_text_frame else ""
        texts, pictures, charts = [], 0, 0
        for shape in slide.shapes:
            if shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
                pictures += 1
            if getattr(shape, "has_chart", False) and shape.has_chart:
                charts += 1
            if getattr(shape, "has_table", False) and shape.has_table:
                rows = [[_cell(c.text) for c in r.cells] for r in shape.table.rows]
                tables.append({"source": f"slide {idx}", "slide": idx, "rows": rows})
            elif shape.has_text_frame and shape.text_frame.text.strip():
                if slide.shapes.title is not None and shape.shape_id == slide.shapes.title.shape_id:
                    continue
                texts.append(shape.text_frame.text)
        notes = slide.notes_slide.notes_text_frame.text if slide.has_notes_slide else ""
        slides.append({"slide": idx, "title": title, "text": texts, "notes": notes,
                       "pictures": pictures, "charts": charts})
        lines.append(f"## Slide {idx}: {title}")
        lines.extend(texts)
        if notes:
            lines.append(f"[notes] {notes}")
    text, truncated = _clip("\n".join(lines))
    cp = prs.core_properties
    meta = {k: str(getattr(cp, k)) for k in ("title", "author", "created", "modified") if getattr(cp, k, None)}
    return {"kind": "pptx", "metadata": meta, "slides": slides, "slide_count": len(slides), "tables": tables,
            "text": text, "truncated": truncated, "warnings": []}


# ---- plain-text family ---------------------------------------------------------------
def read_delimited(path: Path) -> dict:
    text, enc = decode_text(path.read_bytes())
    delim = "\t" if path.suffix.lower() == ".tsv" else ","
    try:
        delim = csv.Sniffer().sniff(text[:20_000], delimiters=",;\t|").delimiter
    except csv.Error:
        pass
    rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    clipped, truncated = _clip(text)
    return {"kind": "csv", "encoding": enc, "delimiter": delim, "row_count": len(rows),
            "columns": len(rows[0]) if rows else 0, "tables": [{"source": "csv", "rows": rows[:MAX_TABLE_ROWS]}],
            "text": clipped, "truncated": truncated or len(rows) > MAX_TABLE_ROWS, "warnings": []}


def read_json(path: Path) -> dict:
    text, enc = decode_text(path.read_bytes())
    try:
        data = json.loads(text)
    except ValueError as exc:
        return {"kind": "json", "valid": False, "error": str(exc), "text": _clip(text)[0], "warnings": ["Invalid JSON"]}
    tables = []
    if isinstance(data, list) and data and all(isinstance(r, dict) for r in data[:100]):
        cols = list(dict.fromkeys(k for r in data[:MAX_TABLE_ROWS] for k in r))
        tables.append({"source": "json records", "rows": [cols] + [[_cell(r.get(c)) for c in cols]
                                                                    for r in data[:MAX_TABLE_ROWS]]})
    summary = ({"type": "object", "keys": list(data)[:200]} if isinstance(data, dict)
               else {"type": "array", "length": len(data)} if isinstance(data, list) else {"type": type(data).__name__})
    pretty, truncated = _clip(json.dumps(data, ensure_ascii=False, indent=2))
    return {"kind": "json", "valid": True, "encoding": enc, "summary": summary, "tables": tables,
            "text": pretty, "truncated": truncated, "warnings": []}


def read_xml(path: Path) -> dict:
    text, enc = decode_text(path.read_bytes())
    if re.search(r"<!ENTITY", text[:200_000], re.IGNORECASE):
        return {"kind": "xml", "parsed": False, "text": _clip(text)[0],
                "warnings": ["XML declares entities; not parsed (entity-expansion guard)"]}
    try:
        root = ET.fromstring(path.read_bytes())
    except ET.ParseError as exc:
        return {"kind": "xml", "parsed": False, "error": str(exc), "text": _clip(text)[0], "warnings": ["Invalid XML"]}
    tags: dict[str, int] = {}
    for el in root.iter():
        tag = el.tag.split("}")[-1]
        tags[tag] = tags.get(tag, 0) + 1
    content, truncated = _clip(" ".join(t.strip() for t in root.itertext() if t.strip()))
    return {"kind": "xml", "parsed": True, "root": root.tag.split("}")[-1], "element_count": sum(tags.values()),
            "tags": dict(sorted(tags.items(), key=lambda kv: -kv[1])[:50]), "text": content, "truncated": truncated,
            "warnings": []}


class _HTMLText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.title, self.tables, self.headings = [], "", [], []
        self._skip = 0
        self._in_title = False
        self._heading = None
        self._row = None
        self._cell = None

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._heading = [int(tag[1]), ""]
        elif tag == "table":
            self.tables.append([])
        elif tag == "tr" and self.tables:
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = ""
        elif tag in ("p", "br", "div", "li"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript"):
            self._skip = max(0, self._skip - 1)
        elif tag == "title":
            self._in_title = False
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6") and self._heading:
            self.headings.append({"level": self._heading[0], "text": self._heading[1].strip()})
            self._heading = None
        elif tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append(self._cell.strip())
            self._cell = None
        elif tag == "tr" and self._row is not None and self.tables:
            self.tables[-1].append(self._row)
            self._row = None

    def handle_data(self, data):
        if self._skip:
            return
        if self._in_title:
            self.title += data
            return
        if self._heading is not None:
            self._heading[1] += data
        if self._cell is not None:
            self._cell += data
        self.parts.append(data)


def read_html(path: Path) -> dict:
    raw, enc = decode_text(path.read_bytes())
    parser = _HTMLText()
    parser.feed(raw)
    text = re.sub(r"\n\s*\n+", "\n\n", "".join(parser.parts)).strip()
    clipped, truncated = _clip(text)
    return {"kind": "html", "title": parser.title.strip(), "headings": parser.headings, "text": clipped,
            "truncated": truncated, "tables": [{"source": f"table {i + 1}", "rows": t[:MAX_TABLE_ROWS]}
                                               for i, t in enumerate(parser.tables) if t], "warnings": []}


def read_textlike(path: Path) -> dict:
    raw = path.read_bytes()
    if b"\x00" in raw[:8000]:
        return {"kind": "binary", "text": "", "warnings": ["File looks binary; no text extracted"]}
    text, enc = decode_text(raw)
    suffix = path.suffix.lower()
    clipped, truncated = _clip(text)
    out = {"kind": "markdown" if suffix in (".md", ".markdown") else ("code" if suffix in CODE_EXT else "text"),
           "encoding": enc, "lines": text.count("\n") + (1 if text and not text.endswith("\n") else 0),
           "text": clipped, "truncated": truncated, "warnings": []}
    if suffix in CODE_EXT:
        out["language"] = CODE_EXT[suffix]
    if out["kind"] == "markdown":
        out["headings"] = [{"level": len(m.group(1)), "text": m.group(2).strip()}
                           for m in re.finditer(r"^(#{1,6})\s+(.+)$", text, re.MULTILINE)]
        from tmi.documents.convert import markdown_tables
        out["tables"] = [{"source": f"table {i + 1}", "rows": t} for i, t in enumerate(markdown_tables(text))]
    return out


# ---- media -------------------------------------------------------------------------------
def read_image(path: Path) -> dict:
    from PIL import ExifTags, Image

    try:
        with Image.open(path) as probe:
            probe.verify()  # integrity check must be the first call after open
        with Image.open(path) as im:
            info = {"kind": "image", "format": im.format, "width": im.width, "height": im.height, "mode": im.mode,
                    "frames": getattr(im, "n_frames", 1)}
            exif = {}
            try:
                for k, v in (im.getexif() or {}).items():
                    name = ExifTags.TAGS.get(k, str(k))
                    if name in ("Make", "Model", "DateTime", "Software", "Orientation", "Artist"):
                        exif[name] = str(v)[:200]
            except Exception:  # noqa: BLE001
                pass
            info["exif"] = exif
    except Exception as exc:  # noqa: BLE001
        raise DocumentError(f"Not a readable image: {exc}") from None
    info.update(text="", warnings=["Image content is not described here; use a vision tool to read it"])
    return info


def ffprobe_path() -> str | None:
    return shutil.which("ffprobe")


def read_av(path: Path, kind: str) -> dict:
    exe = ffprobe_path()
    if not exe:
        return {"kind": kind, "text": "", "warnings": ["ffprobe is not installed; only file size is known"]}
    try:
        proc = subprocess.run([exe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
                              capture_output=True, timeout=30, check=False)
        data = json.loads(proc.stdout or b"{}")
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        raise DocumentError(f"ffprobe failed: {exc}") from None
    fmt = data.get("format") or {}
    if not fmt:
        raise DocumentError(f"Not a readable {kind} file")
    streams = [{k: s.get(k) for k in ("codec_type", "codec_name", "width", "height", "sample_rate", "channels",
                                      "r_frame_rate", "bit_rate") if s.get(k) is not None}
               for s in data.get("streams") or []]
    return {"kind": kind, "container": fmt.get("format_name"), "duration": float(fmt.get("duration") or 0),
            "bit_rate": fmt.get("bit_rate"), "streams": streams,
            "tags": {k: str(v)[:200] for k, v in (fmt.get("tags") or {}).items()}, "text": "",
            "warnings": ["Speech/visual content is not transcribed here; use the transcription or vision tools"]}


# ---- dispatch ------------------------------------------------------------------------------
def read_document(path: Path, *, tables: bool = True, size_limit: int | None = None) -> dict:
    """Read one file that has already passed path policy. Raises DocumentError on bad input."""
    path = Path(path)
    size = check_file_size(path, size_limit)
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        out = read_pdf(path, tables=tables)
    elif suffix == ".docx":
        out = read_docx(path)
    elif suffix in (".xlsx", ".xlsm"):
        out = read_xlsx(path)
    elif suffix == ".pptx":
        out = read_pptx(path)
    elif suffix in (".csv", ".tsv"):
        out = read_delimited(path)
    elif suffix == ".json":
        out = read_json(path)
    elif suffix == ".xml":
        out = read_xml(path)
    elif suffix in (".html", ".htm"):
        out = read_html(path)
    elif suffix == ".zip":
        out = archive.list_zip(path)
        out["text"] = "\n".join(m["name"] for m in out["members"])
    elif suffix in IMAGE_EXT:
        out = read_image(path)
    elif suffix in AUDIO_EXT:
        out = read_av(path, "audio")
    elif suffix in VIDEO_EXT:
        out = read_av(path, "video")
    elif suffix in (".doc", ".xls", ".ppt"):
        raise DocumentError(f"Legacy binary Office format {suffix} is not supported; save it as {suffix}x")
    else:
        out = read_textlike(path)
    out.setdefault("tables", [])
    out.setdefault("warnings", [])
    out.update(name=path.name, size=size, sha256=sha256(path), suffix=suffix)
    return out


def summarize(result: dict, text_chars: int = 4000) -> dict:
    """Compact view for agents/UI: drop bulk values, keep counts and a text preview."""
    slim = {k: v for k, v in result.items() if k not in ("text", "tables", "sheets", "page_info", "slides", "members")}
    slim["text_preview"] = (result.get("text") or "")[:text_chars]
    slim["text_chars"] = len(result.get("text") or "")
    slim["table_count"] = len(result.get("tables") or [])
    slim["tables_preview"] = [{"source": t.get("source"), "rows": t["rows"][:8], "row_count": len(t["rows"])}
                              for t in (result.get("tables") or [])[:10]]
    for key in ("sheets", "slides", "page_info"):
        if key in result:
            slim[key] = [{k: v for k, v in item.items() if k not in ("values", "formulas")} for item in result[key]]
    if "members" in result:
        slim["members"] = result["members"][:200]
    return slim
