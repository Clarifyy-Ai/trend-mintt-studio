"""Deliverable creators: Word, Excel, PowerPoint, PDF, Markdown, CSV, JSON.

Every creator builds into a temp file, re-opens it with an independent reader to check
counts and text, and only then publishes it as a new version (see common.save_deliverable).

Report spec (Word / PDF / Markdown):
    {"title": str, "subtitle": str, "author": str, "brand": bool = True,
     "blocks": [{"type": "heading", "text", "level": 1-4},
                {"type": "paragraph", "text"},
                {"type": "bullets", "items": [...], "numbered": bool},
                {"type": "table", "rows": [[...], ...], "header": bool = True},
                {"type": "image", "path", "width_in": float, "caption"},
                {"type": "page_break"}],
     "markdown": "# alt input: parsed into blocks when blocks are absent"}

PDF text is shaped with HarfBuzz (fpdf2 + uharfbuzz), DejaVu Sans for Latin and
Noto Sans Telugu as the fallback font, so Telugu conjuncts and vowel signs render correctly.
"""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path

from tmi.documents.common import (FONTS_DIR, INK, LIME, LOGO_PATH, MINT, SOFT, TELUGU_FONT, DocumentError,
                                  has_telugu, hex_rgb, resolve_input, save_deliverable)

MAX_BLOCKS = 5_000
MAX_TABLE_CELLS = 200_000
MAX_SLIDES = 300


# ---- spec normalisation ----------------------------------------------------------------
def _norm_ws(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


def normalize_report(ctx, spec: dict) -> dict:
    if not isinstance(spec, dict):
        raise DocumentError("Report spec must be an object")
    blocks = spec.get("blocks")
    if not blocks and spec.get("markdown"):
        from tmi.documents.convert import markdown_to_blocks
        blocks = markdown_to_blocks(str(spec["markdown"]))
    blocks = list(blocks or [])
    if len(blocks) > MAX_BLOCKS:
        raise DocumentError(f"Too many blocks ({len(blocks)}); limit is {MAX_BLOCKS}")
    out = []
    for i, raw in enumerate(blocks):
        if isinstance(raw, str):
            raw = {"type": "paragraph", "text": raw}
        if not isinstance(raw, dict):
            raise DocumentError(f"Block {i + 1} must be an object")
        kind = raw.get("type", "paragraph")
        if kind == "heading":
            out.append({"type": "heading", "text": str(raw.get("text", "")),
                        "level": max(1, min(4, int(raw.get("level") or 1)))})
        elif kind == "paragraph":
            out.append({"type": "paragraph", "text": str(raw.get("text", ""))})
        elif kind == "bullets":
            items = [str(x) for x in raw.get("items") or []]
            out.append({"type": "bullets", "items": items, "numbered": bool(raw.get("numbered"))})
        elif kind == "table":
            rows = [[("" if c is None else str(c)) for c in row] for row in raw.get("rows") or []]
            if not rows:
                raise DocumentError(f"Block {i + 1}: table has no rows")
            width = max(len(r) for r in rows)
            rows = [r + [""] * (width - len(r)) for r in rows]
            if width * len(rows) > MAX_TABLE_CELLS:
                raise DocumentError("Table is too large")
            out.append({"type": "table", "rows": rows, "header": raw.get("header", True) is not False})
        elif kind == "image":
            path = raw.get("path")
            resolved = resolve_input(ctx, path)
            _check_image(resolved)
            out.append({"type": "image", "path": str(resolved), "width_in": float(raw.get("width_in") or 5.5),
                        "caption": str(raw.get("caption") or "")})
        elif kind == "page_break":
            out.append({"type": "page_break"})
        else:
            raise DocumentError(f"Block {i + 1}: unknown type {kind!r}")
    return {"title": str(spec.get("title") or ""), "subtitle": str(spec.get("subtitle") or ""),
            "author": str(spec.get("author") or "Trend Mintt Studio"), "brand": spec.get("brand", True) is not False,
            "blocks": out}


def _check_image(path: Path) -> None:
    from PIL import Image
    try:
        with Image.open(path) as im:
            im.verify()
    except Exception as exc:  # noqa: BLE001
        raise DocumentError(f"Image {Path(path).name} is not a readable image: {exc}") from None


def _expected_texts(report: dict) -> list[str]:
    texts = [report["title"]] if report["title"] else []
    for b in report["blocks"]:
        if b["type"] in ("heading", "paragraph"):
            texts.append(b["text"])
        elif b["type"] == "bullets":
            texts.extend(b["items"])
        elif b["type"] == "table":
            texts.extend(c for r in b["rows"] for c in r)
    return [t for t in texts if t.strip()]


def _count(report: dict, kind: str) -> int:
    return sum(1 for b in report["blocks"] if b["type"] == kind)


def _missing(expected: list[str], haystack: str) -> list[str]:
    hay = _norm_ws(haystack)
    return [t for t in expected if _norm_ws(t) not in hay]


# ---- Word ----------------------------------------------------------------------------------
def _docx_fonts(document) -> None:
    from docx.oxml.ns import qn
    from docx.oxml import OxmlElement

    for name in ("Normal", "Title", "Subtitle", "Heading 1", "Heading 2", "Heading 3", "Heading 4",
                 "List Bullet", "List Number", "Caption"):
        try:
            style = document.styles[name]
        except KeyError:
            continue
        rpr = style.element.get_or_add_rPr()
        fonts = rpr.find(qn("w:rFonts"))
        if fonts is None:
            fonts = OxmlElement("w:rFonts")
            rpr.insert(0, fonts)
        fonts.set(qn("w:cs"), TELUGU_FONT)  # complex-script runs (Telugu) use Noto Sans Telugu


def build_word(report: dict, out: Path) -> None:
    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Inches, Pt, RGBColor

    document = docx.Document()
    _docx_fonts(document)
    document.core_properties.title = report["title"]
    document.core_properties.author = report["author"]
    for name in ("Title", "Heading 1", "Heading 2", "Heading 3"):
        document.styles[name].font.color.rgb = RGBColor(*hex_rgb(INK if name != "Heading 1" else MINT))
    if report["brand"] and LOGO_PATH.is_file():
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn
        header = document.sections[0].header.paragraphs[0]
        header.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        shade = OxmlElement("w:shd")  # logo is white on transparent: ink band behind it
        shade.set(qn("w:val"), "clear")
        shade.set(qn("w:color"), "auto")
        shade.set(qn("w:fill"), INK.lstrip("#"))
        header._p.get_or_add_pPr().append(shade)
        header.add_run().add_picture(str(LOGO_PATH), height=Inches(0.45))
    if report["title"]:
        document.add_heading(report["title"], level=0)
    if report["subtitle"]:
        p = document.add_paragraph(report["subtitle"], style="Subtitle")
        p.runs[0].font.size = Pt(13)
    for b in report["blocks"]:
        if b["type"] == "heading":
            document.add_heading(b["text"], level=b["level"])
        elif b["type"] == "paragraph":
            document.add_paragraph(b["text"])
        elif b["type"] == "bullets":
            for item in b["items"]:
                document.add_paragraph(item, style="List Number" if b["numbered"] else "List Bullet")
        elif b["type"] == "table":
            rows = b["rows"]
            table = document.add_table(rows=len(rows), cols=len(rows[0]))
            table.style = "Light Grid Accent 1"
            for r, row in enumerate(rows):
                for c, value in enumerate(row):
                    cell = table.cell(r, c)
                    cell.text = value
                    if r == 0 and b["header"]:
                        for run in cell.paragraphs[0].runs:
                            run.bold = True
            document.add_paragraph()
        elif b["type"] == "image":
            document.add_picture(b["path"], width=Inches(min(b["width_in"], 6.5)))
            if b["caption"]:
                document.add_paragraph(b["caption"], style="Caption")
        elif b["type"] == "page_break":
            document.add_page_break()
    document.save(str(out))


def validate_word(report: dict, path: Path) -> dict:
    from tmi.documents.readers import docx_blocks

    try:
        blocks, meta = docx_blocks(path)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"re-open failed: {exc}"}
    text = "\n".join(b.get("text", "") or "\n".join(b.get("items", [])) or
                     "\n".join("\t".join(r) for r in b.get("rows", [])) for b in blocks)
    got = {"headings": sum(1 for b in blocks if b["type"] == "heading" and b["level"] > 0),
           "tables": sum(1 for b in blocks if b["type"] == "table"),
           "images": meta.get("images", 0)}
    want = {"headings": _count(report, "heading"), "tables": _count(report, "table"),
            "images": _count(report, "image")}
    missing = _missing(_expected_texts(report), text)
    ok = (got["headings"] == want["headings"] and got["tables"] == want["tables"]
          and got["images"] >= want["images"] and not missing)
    return {"ok": ok, "checked_with": "python-docx re-open", **got, "expected": want,
            "missing_text": missing[:10], "telugu": has_telugu(text),
            **({} if ok else {"error": f"mismatch got={got} want={want} missing={missing[:3]}"})}


def create_word(ctx, name: str, spec: dict) -> dict:
    report = normalize_report(ctx, spec)
    return save_deliverable(ctx, name or report["title"], "docx", lambda p: build_word(report, p),
                            lambda p: validate_word(report, p), kind="word",
                            meta={"title": report["title"], "blocks": len(report["blocks"])})


# ---- PDF -------------------------------------------------------------------------------------
def _pdf_class():
    from fpdf import FPDF

    class BrandPDF(FPDF):
        brand = True

        def footer(self):
            self.set_y(-14)
            self.set_font("DejaVu", size=8)
            self.set_text_color(*hex_rgb("#6B7A6E"))
            self.cell(0, 8, f"Trend Mintt Studio  ·  {self.page_no()}", align="C")

    return BrandPDF


def build_pdf(report: dict, out: Path) -> dict:
    from fpdf.fonts import FontFace

    pdf = _pdf_class()(unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=18)
    pdf.set_margins(18, 18, 18)
    pdf.add_font("DejaVu", "", str(FONTS_DIR / "DejaVuSans.ttf"))
    pdf.add_font("DejaVu", "B", str(FONTS_DIR / "DejaVuSans-Bold.ttf"))
    pdf.add_font("NotoTelugu", "", str(FONTS_DIR / "NotoSansTelugu-Regular.ttf"))
    pdf.add_font("NotoTelugu", "B", str(FONTS_DIR / "NotoSansTelugu-Bold.ttf"))
    pdf.set_fallback_fonts(["NotoTelugu"], exact_match=False)
    shaping = "none"
    try:
        pdf.set_text_shaping(True)
        shaping = "harfbuzz"
    except Exception:  # noqa: BLE001 - uharfbuzz missing: Telugu would be unshaped
        shaping = "none (install uharfbuzz for correct Telugu rendering)"
    pdf.set_title(report["title"] or "Report")
    pdf.set_author(report["author"])
    pdf.add_page()
    ink, mint = hex_rgb(INK), hex_rgb(MINT)
    if report["brand"]:
        pdf.set_fill_color(*hex_rgb(LIME))
        pdf.rect(0, 0, pdf.w, 4, style="F")
        if LOGO_PATH.is_file():  # logo is white on transparent: sit it on an ink badge
            pdf.set_fill_color(*ink)
            pdf.rect(pdf.w - 18 - 26, 7, 26, 15, style="F", round_corners=True, corner_radius=2)
            pdf.image(str(LOGO_PATH), x=pdf.w - 18 - 24, y=8, h=13)
        pdf.set_fill_color(255, 255, 255)
        pdf.set_y(26)
    pdf.set_text_color(*ink)
    if report["title"]:
        pdf.set_font("DejaVu", "B", 22)
        pdf.multi_cell(0, 11, report["title"], new_x="LMARGIN", new_y="NEXT")
    if report["subtitle"]:
        pdf.set_font("DejaVu", "", 13)
        pdf.set_text_color(*hex_rgb("#4A5A4E"))
        pdf.multi_cell(0, 7, report["subtitle"], new_x="LMARGIN", new_y="NEXT")
        pdf.set_text_color(*ink)
    if report["title"] or report["subtitle"]:
        pdf.set_draw_color(*mint)
        pdf.set_line_width(0.8)
        pdf.line(pdf.l_margin, pdf.get_y() + 2, pdf.w - pdf.r_margin, pdf.get_y() + 2)
        pdf.ln(6)
    sizes = {1: 17, 2: 14, 3: 12.5, 4: 11.5}
    for b in report["blocks"]:
        if b["type"] == "heading":
            pdf.ln(2)
            pdf.set_font("DejaVu", "B", sizes[b["level"]])
            pdf.set_text_color(*(mint if b["level"] == 1 else ink))
            pdf.multi_cell(0, sizes[b["level"]] * 0.5, b["text"], new_x="LMARGIN", new_y="NEXT")
            pdf.set_text_color(*ink)
            pdf.ln(1)
        elif b["type"] == "paragraph":
            pdf.set_font("DejaVu", "", 10.5)
            pdf.multi_cell(0, 5.6, b["text"], new_x="LMARGIN", new_y="NEXT")
            pdf.ln(2)
        elif b["type"] == "bullets":
            pdf.set_font("DejaVu", "", 10.5)
            for n, item in enumerate(b["items"], start=1):
                marker = f"{n}." if b["numbered"] else "•"
                pdf.set_x(pdf.l_margin + 3)
                pdf.cell(7, 5.6, marker)
                pdf.multi_cell(0, 5.6, item, new_x="LMARGIN", new_y="NEXT")
            pdf.ln(2)
        elif b["type"] == "table":
            pdf.set_font("DejaVu", "", 9.5)
            heading = FontFace(emphasis="BOLD", color=ink, fill_color=hex_rgb(SOFT))
            with pdf.table(first_row_as_headings=b["header"], headings_style=heading,
                           line_height=6, borders_layout="ALL", cell_fill_mode="NONE") as table:
                for row in b["rows"]:
                    tr = table.row()
                    for value in row:
                        tr.cell(value)
            pdf.ln(3)
        elif b["type"] == "image":
            width = min(b["width_in"] * 25.4, pdf.epw)
            pdf.image(b["path"], w=width, x=pdf.l_margin)
            if b["caption"]:
                pdf.set_font("DejaVu", "", 9)
                pdf.multi_cell(0, 5, b["caption"], new_x="LMARGIN", new_y="NEXT")
            pdf.ln(2)
        elif b["type"] == "page_break":
            pdf.add_page()
    pdf.output(str(out))
    return {"text_shaping": shaping}


def validate_pdf(report: dict, path: Path) -> dict:
    import pymupdf

    try:
        with pymupdf.open(path) as doc:
            pages = doc.page_count
            text = "\n".join(p.get_text("text") for p in doc)
            images = sum(len(p.get_images()) for p in doc)
            tables = 0
            for p in list(doc)[:40]:
                try:
                    tables += len(p.find_tables().tables)
                except Exception:  # noqa: BLE001
                    pass
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"re-open failed: {exc}"}
    missing = _missing(_expected_texts(report), text)
    want_images = _count(report, "image") + (1 if report["brand"] and LOGO_PATH.is_file() else 0)
    ok = pages > 0 and not missing and images >= want_images
    return {"ok": ok, "checked_with": "PyMuPDF re-open", "pages": pages, "images": images,
            "tables_detected": tables, "tables_expected": _count(report, "table"), "missing_text": missing[:10],
            "telugu": has_telugu(text),
            **({} if ok else {"error": f"pages={pages} images={images}/{want_images} missing={missing[:3]}"})}


def create_pdf(ctx, name: str, spec: dict) -> dict:
    report = normalize_report(ctx, spec)
    info: dict = {}

    def build(p: Path) -> None:
        info.update(build_pdf(report, p))

    rec = save_deliverable(ctx, name or report["title"], "pdf", build, lambda p: validate_pdf(report, p),
                           kind="pdf", meta={"title": report["title"], "blocks": len(report["blocks"]),
                                             "engine": "fpdf2", "fonts": ["DejaVu Sans", TELUGU_FONT]})
    rec["text_shaping"] = info.get("text_shaping")
    return rec


# ---- Markdown / CSV / JSON --------------------------------------------------------------------
def report_to_markdown(report: dict) -> str:
    lines: list[str] = []
    if report["title"]:
        lines += [f"# {report['title']}", ""]
    if report["subtitle"]:
        lines += [f"_{report['subtitle']}_", ""]
    for b in report["blocks"]:
        if b["type"] == "heading":
            lines += ["#" * min(6, b["level"] + (1 if report["title"] else 0)) + " " + b["text"], ""]
        elif b["type"] == "paragraph":
            lines += [b["text"], ""]
        elif b["type"] == "bullets":
            lines += [(f"{i}. " if b["numbered"] else "- ") + item for i, item in enumerate(b["items"], 1)] + [""]
        elif b["type"] == "table":
            esc = [[c.replace("|", "\\|").replace("\n", " ") for c in r] for r in b["rows"]]
            lines.append("| " + " | ".join(esc[0]) + " |")
            lines.append("|" + "---|" * len(esc[0]))
            lines += ["| " + " | ".join(r) + " |" for r in esc[1:]] + [""]
        elif b["type"] == "image":
            lines += [f"![{b['caption'] or Path(b['path']).name}]({Path(b['path']).as_posix()})", ""]
        elif b["type"] == "page_break":
            lines += ["---", ""]
    return "\n".join(lines).rstrip() + "\n"


def create_markdown(ctx, name: str, spec: dict) -> dict:
    report = normalize_report(ctx, spec)
    text = report_to_markdown(report)

    def validate(p: Path) -> dict:
        from tmi.documents.convert import markdown_tables
        back = p.read_text(encoding="utf-8")
        heads = len(re.findall(r"^#{1,6} ", back, re.MULTILINE))
        want = _count(report, "heading") + (1 if report["title"] else 0)
        tables = len(markdown_tables(back))
        ok = back == text and heads == want and tables == _count(report, "table")
        return {"ok": ok, "headings": heads, "tables": tables, "telugu": has_telugu(back),
                **({} if ok else {"error": "markdown read-back mismatch"})}

    return save_deliverable(ctx, name or report["title"], "md",
                            lambda p: p.write_text(text, encoding="utf-8", newline="\n"), validate, kind="markdown")


def create_csv(ctx, name: str, spec: dict) -> dict:
    rows = spec.get("rows") if isinstance(spec, dict) else None
    if not isinstance(rows, list) or not rows:
        raise DocumentError("CSV spec needs non-empty 'rows'")
    rows = [["" if c is None else str(c) for c in r] for r in rows]

    def build(p: Path) -> None:
        with open(p, "w", encoding="utf-8-sig", newline="") as fh:  # BOM so Excel shows Telugu correctly
            csv.writer(fh).writerows(rows)

    def validate(p: Path) -> dict:
        with open(p, encoding="utf-8-sig", newline="") as fh:
            back = list(csv.reader(fh))
        ok = back == rows
        return {"ok": ok, "rows": len(back), **({} if ok else {"error": "CSV read-back differs"})}

    return save_deliverable(ctx, name, "csv", build, validate, kind="csv")


def create_json(ctx, name: str, spec: dict) -> dict:
    if not isinstance(spec, dict) or "data" not in spec:
        raise DocumentError("JSON spec needs 'data'")
    data = spec["data"]
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"

    def validate(p: Path) -> dict:
        ok = json.loads(p.read_text(encoding="utf-8")) == data
        return {"ok": ok, **({} if ok else {"error": "JSON read-back differs"})}

    return save_deliverable(ctx, name, "json", lambda p: p.write_text(text, encoding="utf-8"), validate, kind="json")


# ---- Excel ----------------------------------------------------------------------------------------
def build_excel(sheets: list[dict], out: Path) -> None:
    import openpyxl
    from openpyxl.chart import BarChart, LineChart, PieChart, Reference
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.utils.cell import range_boundaries

    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    head_fill = PatternFill("solid", fgColor=MINT.lstrip("#"))
    for sheet in sheets:
        ws = wb.create_sheet(sheet["name"])
        for row in sheet["rows"]:
            ws.append(row)
        if sheet["header"] and sheet["rows"]:
            for cell in ws[1]:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = head_fill
                cell.alignment = Alignment(vertical="center")
            ws.freeze_panes = sheet.get("freeze") or "A2"
        for target, fmt in (sheet.get("number_formats") or {}).items():
            if re.fullmatch(r"[A-Z]{1,3}", target):
                start = 2 if sheet["header"] else 1
                cells = [ws[f"{target}{r}"] for r in range(start, ws.max_row + 1)]
            else:
                min_c, min_r, max_c, max_r = range_boundaries(target)
                cells = [c for row in ws.iter_rows(min_row=min_r, max_row=max_r, min_col=min_c, max_col=max_c)
                         for c in row]
            for c in cells:
                c.number_format = fmt
        widths = sheet.get("column_widths") or {}
        for idx in range(1, ws.max_column + 1):
            letter = get_column_letter(idx)
            if letter in widths:
                ws.column_dimensions[letter].width = float(widths[letter])
            else:
                longest = max((len(str(c.value)) for c in ws[letter] if c.value is not None
                               and not str(c.value).startswith("=")), default=8)
                ws.column_dimensions[letter].width = min(60, max(9, longest + 2))
        for ch in sheet.get("charts") or []:
            kind = (ch.get("type") or "bar").lower()
            chart = {"bar": BarChart, "column": BarChart, "line": LineChart, "pie": PieChart}.get(kind)
            if chart is None:
                raise DocumentError(f"Unknown chart type {kind!r}")
            chart = chart()
            if kind == "bar":
                chart.type = "bar"
            elif kind == "column":
                chart.type = "col"
            chart.title = ch.get("title") or None
            if kind != "pie":
                chart.y_axis.title = ch.get("y_title")
                chart.x_axis.title = ch.get("x_title")
            min_c, min_r, max_c, max_r = range_boundaries(ch["data"])
            chart.add_data(Reference(ws, min_col=min_c, min_row=min_r, max_col=max_c, max_row=max_r),
                           titles_from_data=ch.get("titles_from_data", True))
            if ch.get("categories"):
                c1, r1, c2, r2 = range_boundaries(ch["categories"])
                chart.set_categories(Reference(ws, min_col=c1, min_row=r1, max_col=c2, max_row=r2))
            chart.width, chart.height = float(ch.get("width", 16)), float(ch.get("height", 8))
            ws.add_chart(chart, ch.get("anchor") or f"{get_column_letter(ws.max_column + 2)}2")
    wb.properties.creator = "Trend Mintt Studio"
    wb.save(str(out))


def _normalize_sheets(spec: dict) -> list[dict]:
    sheets = spec.get("sheets") if isinstance(spec, dict) else None
    if not sheets and isinstance(spec, dict) and spec.get("rows"):
        sheets = [{"name": "Sheet1", "rows": spec["rows"]}]
    if not isinstance(sheets, list) or not sheets:
        raise DocumentError("Excel spec needs 'sheets': [{name, rows}]")
    out, names = [], set()
    for i, s in enumerate(sheets):
        name = re.sub(r"[\[\]:*?/\\]", "_", str(s.get("name") or f"Sheet{i + 1}"))[:31]
        if name.lower() in names:
            raise DocumentError(f"Duplicate sheet name {name!r}")
        names.add(name.lower())
        rows = [list(r) for r in s.get("rows") or []]
        if sum(len(r) for r in rows) > MAX_TABLE_CELLS:
            raise DocumentError(f"Sheet {name!r} is too large")
        out.append({**s, "name": name, "rows": rows, "header": s.get("header", True) is not False})
    return out


def validate_excel(sheets: list[dict], path: Path) -> dict:
    import openpyxl

    try:
        wb = openpyxl.load_workbook(path, data_only=False)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"re-open failed: {exc}"}
    report, problems = [], []
    if wb.sheetnames != [s["name"] for s in sheets]:
        problems.append(f"sheet names {wb.sheetnames}")
    for s in sheets:
        if s["name"] not in wb.sheetnames:
            continue
        ws = wb[s["name"]]
        want_rows = len(s["rows"])
        want_formulas = sum(1 for r in s["rows"] for v in r if isinstance(v, str) and v.startswith("="))
        got_formulas = sum(1 for row in ws.iter_rows() for c in row if isinstance(c.value, str)
                           and c.value.startswith("="))
        got_rows = ws.max_row if want_rows else 0
        charts = len(getattr(ws, "_charts", []))
        want_charts = len(s.get("charts") or [])
        fmt_ok = True
        for target, fmt in (s.get("number_formats") or {}).items():
            probe = f"{target}{2 if s['header'] else 1}" if re.fullmatch(r"[A-Z]{1,3}", target) else target.split(":")[0]
            if ws[probe].value is not None and ws[probe].number_format != fmt:
                fmt_ok = False
        report.append({"sheet": s["name"], "rows": got_rows, "formulas": got_formulas, "charts": charts})
        if got_rows != want_rows or got_formulas != want_formulas or charts != want_charts or not fmt_ok:
            problems.append(f"{s['name']}: rows {got_rows}/{want_rows} formulas {got_formulas}/{want_formulas} "
                            f"charts {charts}/{want_charts} formats_ok={fmt_ok}")
    ok = not problems
    return {"ok": ok, "checked_with": "openpyxl re-open", "sheets": report,
            **({} if ok else {"error": "; ".join(problems)})}


def create_excel(ctx, name: str, spec: dict) -> dict:
    sheets = _normalize_sheets(spec)
    return save_deliverable(ctx, name or "workbook", "xlsx", lambda p: build_excel(sheets, p),
                            lambda p: validate_excel(sheets, p), kind="excel",
                            meta={"sheets": [s["name"] for s in sheets],
                                  "note": "Formulas are stored; Excel/LibreOffice compute values on open"})


# ---- PowerPoint ------------------------------------------------------------------------------------
def _normalize_deck(ctx, spec: dict) -> dict:
    if not isinstance(spec, dict):
        raise DocumentError("Deck spec must be an object")
    slides = list(spec.get("slides") or [])
    if not slides and not spec.get("title"):
        raise DocumentError("Deck spec needs 'title' and/or 'slides'")
    if len(slides) > MAX_SLIDES:
        raise DocumentError(f"Too many slides; limit is {MAX_SLIDES}")
    out = []
    for i, s in enumerate(slides):
        if not isinstance(s, dict):
            raise DocumentError(f"Slide {i + 1} must be an object")
        layout = s.get("layout") or ("chart" if s.get("chart") else "image" if s.get("image")
                                     else "table" if s.get("rows") else "content")
        item = {"layout": layout, "title": str(s.get("title") or ""), "notes": str(s.get("notes") or "")}
        if layout == "content":
            item["bullets"] = [str(b) for b in s.get("bullets") or []]
            item["text"] = str(s.get("text") or "")
        elif layout == "image":
            path = resolve_input(ctx, s.get("image"))
            _check_image(path)
            item.update(image=str(path), caption=str(s.get("caption") or ""))
        elif layout == "chart":
            ch = s.get("chart") or {}
            cats = [str(c) for c in ch.get("categories") or []]
            series = [{"name": str(x.get("name") or f"Series {j + 1}"), "values": [float(v) for v in x.get("values") or []]}
                      for j, x in enumerate(ch.get("series") or [])]
            if not cats or not series or any(len(x["values"]) != len(cats) for x in series):
                raise DocumentError(f"Slide {i + 1}: chart needs categories and equal-length series values")
            item["chart"] = {"type": (ch.get("type") or "column").lower(), "categories": cats, "series": series}
        elif layout == "table":
            rows = [["" if c is None else str(c) for c in r] for r in s.get("rows") or []]
            if not rows:
                raise DocumentError(f"Slide {i + 1}: table has no rows")
            width = max(len(r) for r in rows)
            item["rows"] = [r + [""] * (width - len(r)) for r in rows]
        elif layout != "section":
            raise DocumentError(f"Slide {i + 1}: unknown layout {layout!r}")
        out.append(item)
    return {"title": str(spec.get("title") or ""), "subtitle": str(spec.get("subtitle") or ""),
            "brand": spec.get("brand", True) is not False, "slides": out}


def _set_text(frame, text: str, size: int, color: str, bold: bool = False) -> None:
    frame.text = text
    for para in frame.paragraphs:
        for run in para.runs:
            _style_run(run, size, color, bold)


def _style_run(run, size: int, color: str, bold: bool = False) -> None:
    from pptx.dml.color import RGBColor
    from pptx.oxml.ns import qn
    from pptx.util import Pt

    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = RGBColor(*hex_rgb(color))
    run.font.name = "Calibri"
    rpr = run._r.get_or_add_rPr()
    cs = rpr.find(qn("a:cs"))
    if cs is None:
        cs = rpr.makeelement(qn("a:cs"), {})
        rpr.append(cs)
    cs.set("typeface", TELUGU_FONT)  # complex-script (Telugu) runs use Noto Sans Telugu


def build_pptx(deck: dict, out: Path) -> None:
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.dml.color import RGBColor
    from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import PP_ALIGN
    from pptx.util import Emu, Inches, Pt

    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    W, H = prs.slide_width, prs.slide_height

    def band(slide, color: str, top, height):
        shape = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, top, W, height)
        shape.fill.solid()
        shape.fill.fore_color.rgb = RGBColor(*hex_rgb(color))
        shape.line.fill.background()
        return shape

    def logo(slide, left, top, height, badge=True):
        if deck["brand"] and LOGO_PATH.is_file():
            if badge:  # logo is white on transparent: ink badge keeps it visible on white slides
                pad = Inches(0.08)
                box = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, left - pad, top - pad,
                                             int(height * 1.48) + 2 * pad, height + 2 * pad)
                box.fill.solid()
                box.fill.fore_color.rgb = RGBColor(*hex_rgb(INK))
                box.line.fill.background()
            slide.shapes.add_picture(str(LOGO_PATH), left, top, height=height)

    def titled(item):
        slide = prs.slides.add_slide(prs.slide_layouts[5])  # Title Only
        bg = slide.background.fill
        bg.solid()
        bg.fore_color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
        band(slide, LIME, 0, Inches(0.12))
        t = slide.shapes.title
        t.left, t.top, t.width, t.height = Inches(0.6), Inches(0.35), W - Inches(2.6), Inches(1.0)
        _set_text(t.text_frame, item["title"], 30, INK, bold=True)
        t.text_frame.paragraphs[0].alignment = PP_ALIGN.LEFT
        logo(slide, W - Inches(1.75), Inches(0.4), Inches(0.7))
        if item.get("notes"):
            slide.notes_slide.notes_text_frame.text = item["notes"]
        return slide

    # title slide
    if deck["title"]:
        slide = prs.slides.add_slide(prs.slide_layouts[0])
        bg = slide.background.fill
        bg.solid()
        bg.fore_color.rgb = RGBColor(*hex_rgb(MINT))
        band(slide, LIME, H - Inches(0.4), Inches(0.4))
        _set_text(slide.shapes.title.text_frame, deck["title"], 44, "#FFFFFF", bold=True)
        sub = slide.placeholders[1]
        _set_text(sub.text_frame, deck["subtitle"] or "Trend Mintt Studio", 20, INK)
        logo(slide, Inches(0.6), Inches(0.5), Inches(1.1), badge=False)
    for item in deck["slides"]:
        layout = item["layout"]
        if layout == "section":
            slide = prs.slides.add_slide(prs.slide_layouts[5])
            bg = slide.background.fill
            bg.solid()
            bg.fore_color.rgb = RGBColor(*hex_rgb(INK))
            t = slide.shapes.title
            t.top, t.height = Inches(2.8), Inches(1.5)
            _set_text(t.text_frame, item["title"], 40, LIME, bold=True)
            if item["notes"]:
                slide.notes_slide.notes_text_frame.text = item["notes"]
            continue
        slide = titled(item)
        body_top, body_left = Inches(1.6), Inches(0.7)
        body_w, body_h = W - Inches(1.4), H - Inches(2.2)
        if layout == "content":
            box = slide.shapes.add_textbox(body_left, body_top, body_w, body_h)
            tf = box.text_frame
            tf.word_wrap = True
            lines = ([item["text"]] if item["text"] else []) + item["bullets"]
            for n, line in enumerate(lines):
                para = tf.paragraphs[0] if n == 0 else tf.add_paragraph()
                is_bullet = n >= (1 if item["text"] else 0)
                run = para.add_run()
                run.text = ("•  " if is_bullet else "") + line
                _style_run(run, 22 if is_bullet else 20, INK)
                para.space_after = Pt(10)
        elif layout == "image":
            from PIL import Image
            with Image.open(item["image"]) as im:
                ratio = im.width / max(im.height, 1)
            max_w, max_h = body_w, body_h - (Inches(0.6) if item["caption"] else 0)
            width = min(max_w, int(max_h * ratio))
            height = int(width / ratio)
            slide.shapes.add_picture(item["image"], int((W - width) / 2), body_top, Emu(width), Emu(height))
            if item["caption"]:
                cap = slide.shapes.add_textbox(body_left, body_top + height + Inches(0.1), body_w, Inches(0.5))
                _set_text(cap.text_frame, item["caption"], 14, "#4A5A4E")
        elif layout == "chart":
            ch = item["chart"]
            data = CategoryChartData()
            data.categories = ch["categories"]
            for s in ch["series"]:
                data.add_series(s["name"], s["values"])
            kind = {"bar": XL_CHART_TYPE.BAR_CLUSTERED, "column": XL_CHART_TYPE.COLUMN_CLUSTERED,
                    "line": XL_CHART_TYPE.LINE_MARKERS, "pie": XL_CHART_TYPE.PIE}.get(ch["type"],
                                                                                    XL_CHART_TYPE.COLUMN_CLUSTERED)
            frame = slide.shapes.add_chart(kind, body_left, body_top, body_w, body_h, data)
            chart = frame.chart
            chart.has_legend = len(ch["series"]) > 1 or ch["type"] == "pie"
            if chart.has_legend:
                chart.legend.position = XL_LEGEND_POSITION.BOTTOM
                chart.legend.include_in_layout = False
            palette = [MINT, LIME, INK, "#6B7A6E", "#F5C451"]
            if ch["type"] == "pie":
                for idx, point in enumerate(chart.plots[0].series[0].points):
                    point.format.fill.solid()
                    point.format.fill.fore_color.rgb = RGBColor(*hex_rgb(palette[idx % len(palette)]))
            else:
                for idx, series in enumerate(chart.plots[0].series):
                    fmt = series.format
                    if ch["type"] == "line":
                        fmt.line.color.rgb = RGBColor(*hex_rgb(palette[idx % len(palette)]))
                    else:
                        fmt.fill.solid()
                        fmt.fill.fore_color.rgb = RGBColor(*hex_rgb(palette[idx % len(palette)]))
        elif layout == "table":
            rows = item["rows"]
            row_h = Inches(0.45)
            frame = slide.shapes.add_table(len(rows), len(rows[0]), body_left, body_top, body_w,
                                           min(body_h, row_h * len(rows)))
            for r, row in enumerate(rows):
                for c, value in enumerate(row):
                    cell = frame.table.cell(r, c)
                    cell.text = value
                    for para in cell.text_frame.paragraphs:
                        for run in para.runs:
                            _style_run(run, 14, "#FFFFFF" if r == 0 else INK, bold=r == 0)
                    if r == 0:
                        cell.fill.solid()
                        cell.fill.fore_color.rgb = RGBColor(*hex_rgb(MINT))
    prs.core_properties.title = deck["title"]
    prs.core_properties.author = "Trend Mintt Studio"
    prs.save(str(out))


def validate_pptx(deck: dict, path: Path) -> dict:
    from tmi.documents.readers import read_pptx

    try:
        back = read_pptx(path)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"re-open failed: {exc}"}
    want_slides = len(deck["slides"]) + (1 if deck["title"] else 0)
    slides = back["slides"]
    offset = 1 if deck["title"] else 0
    titles_ok = all(slides[i + offset]["title"] == s["title"] for i, s in enumerate(deck["slides"])
                    if i + offset < len(slides))
    charts = sum(s["charts"] for s in slides)
    tables = len(back["tables"])
    want_charts = sum(1 for s in deck["slides"] if s["layout"] == "chart")
    want_tables = sum(1 for s in deck["slides"] if s["layout"] == "table")
    want_pics = sum(1 for s in deck["slides"] if s["layout"] == "image")
    pics = sum(s["pictures"] for s in slides)
    expected_text = [deck["title"]] + [s["title"] for s in deck["slides"]] + \
        [b for s in deck["slides"] for b in s.get("bullets", [])]
    all_text = back["text"] + "\n" + "\n".join(c for t in back["tables"] for r in t["rows"] for c in r)
    missing = _missing([t for t in expected_text if t], all_text)
    notes_ok = all(slides[i + offset]["notes"] == s["notes"] for i, s in enumerate(deck["slides"])
                   if s["notes"] and i + offset < len(slides))
    ok = (len(slides) == want_slides and titles_ok and charts == want_charts and tables == want_tables
          and pics >= want_pics and not missing and notes_ok)
    return {"ok": ok, "checked_with": "python-pptx re-open", "slides": len(slides), "charts": charts,
            "tables": tables, "pictures": pics, "notes_ok": notes_ok, "missing_text": missing[:10],
            "telugu": has_telugu(all_text),
            **({} if ok else {"error": f"slides {len(slides)}/{want_slides} charts {charts}/{want_charts} "
                                       f"tables {tables}/{want_tables} titles_ok={titles_ok} missing={missing[:3]}"})}


def create_pptx(ctx, name: str, spec: dict) -> dict:
    deck = _normalize_deck(ctx, spec)
    return save_deliverable(ctx, name or deck["title"], "pptx", lambda p: build_pptx(deck, p),
                            lambda p: validate_pptx(deck, p), kind="pptx",
                            meta={"title": deck["title"], "slides": len(deck["slides"]) + (1 if deck["title"] else 0),
                                  "theme": {"mint": MINT, "lime": LIME, "ink": INK}})


CREATORS = {"word": create_word, "docx": create_word, "excel": create_excel, "xlsx": create_excel,
            "pptx": create_pptx, "powerpoint": create_pptx, "pdf": create_pdf, "markdown": create_markdown,
            "md": create_markdown, "csv": create_csv, "json": create_json}


def create(ctx, fmt: str, name: str, spec: dict) -> dict:
    fn = CREATORS.get((fmt or "").lower())
    if fn is None:
        raise DocumentError(f"Unknown format {fmt!r}; use one of {sorted(set(CREATORS))}")
    return fn(ctx, name, spec or {})

