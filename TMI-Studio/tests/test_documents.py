"""Document intelligence: real create -> read-back round trips for every format, guards, tools."""

import json
import re
import wave
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from tmi.documents import archive, common, compare, convert, creators, readers
from tmi.documents.common import DocumentError, list_deliverables
from tmi.documents.tools import TOOLS

TELUGU = "తెలుగు భాష క్షేమం శ్రీ"
TOOL = {t["name"]: t["handler"] for t in TOOLS}


def _ns(text):
    return re.sub(r"\s+", "", text or "")


@pytest.fixture
def ctx(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    return {"data_dir": data}


@pytest.fixture
def chart_png(ctx):
    path = ctx["data_dir"] / "inputs" / "chart.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (320, 180), (43, 182, 115)).save(path)
    return path


def _report(image=None):
    blocks = [
        {"type": "heading", "level": 1, "text": "Summary"},
        {"type": "paragraph", "text": "Quarterly results for the studio channel."},
        {"type": "paragraph", "text": TELUGU},
        {"type": "bullets", "items": ["Views up 12%", "Subscribers up 8%"]},
        {"type": "heading", "level": 2, "text": "Numbers"},
        {"type": "table", "rows": [["Month", "Views", "Note"], ["Jan", "1200", "start"], ["Feb", "1500", TELUGU]]},
    ]
    if image:
        blocks.append({"type": "image", "path": str(image), "width_in": 3, "caption": "Growth chart"})
    return {"title": "Channel Report", "subtitle": "Q1", "blocks": blocks}


def _path(rec):
    return Path(rec["path"])


# ---- creators: round trips ---------------------------------------------------------------
def test_word_round_trip_with_telugu_table_image(ctx, chart_png):
    rec = creators.create_word(ctx, "Channel Report", _report(chart_png))
    assert rec["validation"]["ok"] and rec["version"] == 1 and rec["format"] == "docx"
    back = readers.read_docx(_path(rec))
    assert [h["text"] for h in back["headings"]] == ["Channel Report", "Summary", "Numbers"]
    assert back["tables"][0]["rows"][2] == ["Feb", "1500", TELUGU]
    assert TELUGU in back["text"]
    assert back["metadata"]["images"] == 1  # body image
    import docx
    header = docx.Document(str(_path(rec))).sections[0].header
    assert header._element.xpath(".//a:blip")  # brand logo in the header
    sidecar = _path(rec).with_name(_path(rec).name + ".json")
    assert json.loads(sidecar.read_text(encoding="utf-8"))["sha256"] == rec["sha256"]


def test_versioning_creates_next_version(ctx):
    a = creators.create_markdown(ctx, "notes", {"markdown": "# Notes\n\nfirst"})
    b = creators.create_markdown(ctx, "notes", {"markdown": "# Notes\n\nsecond"})
    assert (a["version"], b["version"]) == (1, 2)
    assert {d["id"] for d in list_deliverables(ctx)} == {a["id"], b["id"]}
    assert _path(a).read_text(encoding="utf-8") != _path(b).read_text(encoding="utf-8")


def test_excel_round_trip_formulas_formats_chart(ctx):
    spec = {"sheets": [{
        "name": "Sales",
        "rows": [["Month", "Units", "Price", "Revenue"],
                 ["Jan", 10, 2.5, "=B2*C2"], ["Feb", 12, 2.5, "=B3*C3"], ["Mar", 9, 3, "=B4*C4"],
                 ["Total", "=SUM(B2:B4)", None, "=SUM(D2:D4)"]],
        "number_formats": {"C": "#,##0.00", "D2:D5": "#,##0.00"},
        "charts": [{"type": "column", "title": "Revenue", "data": "D1:D4", "categories": "A2:A4", "anchor": "F2"}],
    }, {"name": "తెలుగు", "rows": [["పేరు", "విలువ"], [TELUGU, 1]]}]}
    rec = creators.create_excel(ctx, "sales", spec)
    assert rec["validation"]["ok"], rec["validation"]
    back = readers.read_xlsx(_path(rec))
    assert back["sheet_names"] == ["Sales", "తెలుగు"]
    sales = back["sheets"][0]
    assert sales["formula_count"] == 5 and sales["charts"] == 1
    assert {"cell": "D2", "formula": "=B2*C2", "cached_value": None} in sales["formulas"]
    import openpyxl
    ws = openpyxl.load_workbook(_path(rec))["Sales"]
    assert ws["C2"].number_format == "#,##0.00" and ws["D5"].number_format == "#,##0.00"
    assert back["tables"][1]["rows"][1][0] == TELUGU


def test_pptx_round_trip_all_layouts_and_telugu(ctx, chart_png):
    spec = {"title": "Launch Plan", "subtitle": "Trend Mintt", "slides": [
        {"layout": "content", "title": "Goals", "bullets": ["Grow reach", TELUGU], "notes": "Say hello"},
        {"layout": "image", "title": "Chart", "image": str(chart_png), "caption": "Growth"},
        {"layout": "chart", "title": "Views", "chart": {"type": "column", "categories": ["Jan", "Feb"],
                                                         "series": [{"name": "Views", "values": [1, 2]}]}},
        {"layout": "table", "title": "Plan", "rows": [["Week", "Task"], ["1", TELUGU]]},
        {"layout": "section", "title": "Thanks"},
    ]}
    rec = creators.create_pptx(ctx, "launch", spec)
    assert rec["validation"]["ok"], rec["validation"]
    back = readers.read_pptx(_path(rec))
    assert back["slide_count"] == 6
    assert [s["title"] for s in back["slides"]] == ["Launch Plan", "Goals", "Chart", "Views", "Plan", "Thanks"]
    assert back["slides"][1]["notes"] == "Say hello"
    assert back["slides"][3]["charts"] == 1
    assert back["tables"][0]["rows"][1] == ["1", TELUGU]
    assert TELUGU in back["text"]
    assert back["slides"][2]["pictures"] >= 2  # logo + image


def test_pdf_round_trip_tables_and_shaped_telugu(ctx, chart_png):
    rec = creators.create_pdf(ctx, "report pdf", _report(chart_png))
    assert rec["validation"]["ok"], rec["validation"]
    assert rec["text_shaping"] == "harfbuzz"
    back = readers.read_pdf(_path(rec))
    assert TELUGU in back["text"]  # shaped glyphs map back to the original Unicode
    assert not back["needs_ocr"]
    tables = [t["rows"] for t in back["tables"]]
    assert any(t[0] == ["Month", "Views", "Note"] and t[1] == ["Jan", "1200", "start"] for t in tables)
    telugu_cell = next(t[2][2] for t in tables if t[0][0] == "Month")
    assert sorted(_ns(telugu_cell)) == sorted(_ns(TELUGU))  # same characters (cell order may vary)
    import pymupdf
    with pymupdf.open(_path(rec)) as doc:
        fonts = {f[3] for page in doc for f in page.get_fonts()}
    assert any("NotoSansTelugu" in f for f in fonts)


def test_harfbuzz_shapes_telugu_conjuncts():
    """Shaping proof: a Telugu conjunct cluster becomes fewer glyphs than code points."""
    import uharfbuzz as hb
    font = hb.Font(hb.Face(hb.Blob.from_file_path(str(common.FONTS_DIR / "NotoSansTelugu-Regular.ttf"))))
    buf = hb.Buffer()
    buf.add_str("క్షే")
    buf.guess_segment_properties()
    hb.shape(font, buf, {})
    assert len(buf.glyph_infos) < len("క్షే")


def test_markdown_csv_json_round_trip(ctx):
    md = creators.create_markdown(ctx, "md", _report())
    back = readers.read_document(_path(md))
    assert back["kind"] == "markdown" and back["tables"][0]["rows"][2] == ["Feb", "1500", TELUGU]
    rows = [["a", "b"], ["1", TELUGU], ["x,y", 'q"uote']]
    c = creators.create_csv(ctx, "rows", {"rows": rows})
    assert readers.read_document(_path(c))["tables"][0]["rows"] == rows
    data = [{"name": TELUGU, "n": 1}, {"name": "b", "n": 2}]
    j = creators.create_json(ctx, "data", {"data": data})
    back = readers.read_document(_path(j))
    assert json.loads(back["text"]) == data and back["tables"][0]["rows"][0] == ["name", "n"]


def test_failed_validation_publishes_nothing(ctx, monkeypatch):
    monkeypatch.setattr(creators, "validate_word", lambda report, p: {"ok": False, "error": "forced"})
    with pytest.raises(DocumentError, match="forced"):
        creators.create_word(ctx, "bad", _report())
    assert list_deliverables(ctx) == []
    assert not list((ctx["data_dir"] / "deliverables" / "bad").glob("*.docx"))


# ---- readers ------------------------------------------------------------------------------
def test_scanned_pdf_reports_needs_ocr(ctx, chart_png):
    import pymupdf
    path = ctx["data_dir"] / "scan.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_image(page.rect, filename=str(chart_png))
    doc.save(path)
    doc.close()
    res = readers.read_document(path)
    assert res["needs_ocr"] and res["ocr_pages"] == [1] and res["text"].strip() == ""
    assert any("OCR" in w for w in res["warnings"])


def test_text_family_readers(ctx):
    d = ctx["data_dir"]
    (d / "a.xml").write_text("<root><item>one</item><item>two</item></root>", encoding="utf-8")
    (d / "bomb.xml").write_text('<!DOCTYPE x [<!ENTITY a "aaaa">]><x>&a;</x>', encoding="utf-8")
    (d / "p.html").write_text("<html><title>T</title><h1>Head</h1><script>x()</script>"
                              "<table><tr><th>k</th><th>v</th></tr><tr><td>1</td><td>2</td></tr></table></html>",
                              encoding="utf-8")
    (d / "code.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    xml = readers.read_document(d / "a.xml")
    assert xml["parsed"] and xml["tags"]["item"] == 2
    assert not readers.read_document(d / "bomb.xml")["parsed"]
    html = readers.read_document(d / "p.html")
    assert html["title"] == "T" and html["tables"][0]["rows"] == [["k", "v"], ["1", "2"]] and "x()" not in html["text"]
    code = readers.read_document(d / "code.py")
    assert code["kind"] == "code" and code["language"] == "python" and code["lines"] == 2


def test_media_metadata(ctx, chart_png):
    img = readers.read_document(chart_png)
    assert (img["kind"], img["width"], img["height"]) == ("image", 320, 180)
    if not readers.ffprobe_path():
        pytest.skip("ffprobe not installed")
    wav = ctx["data_dir"] / "tone.wav"
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\x00\x00" * 8000)
    res = readers.read_document(wav)
    assert res["kind"] == "audio" and abs(res["duration"] - 1.0) < 0.05


def test_oversized_file_rejected(ctx, monkeypatch):
    path = ctx["data_dir"] / "big.txt"
    path.write_bytes(b"x" * 5000)
    with pytest.raises(DocumentError, match="limit"):
        readers.read_document(path, size_limit=1000)
    monkeypatch.setattr(common, "MAX_READ_BYTES", 1000)
    assert "limit" in TOOL["doc_read"](ctx, {"path": str(path)})["error"]


def test_path_policy_blocks_outside_and_secrets(ctx, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    assert "outside" in TOOL["doc_read"](ctx, {"path": str(outside)})["error"]
    (ctx["data_dir"] / ".env").write_text("KEY=1", encoding="utf-8")
    assert "secret" in TOOL["doc_read"](ctx, {"path": ".env"})["error"]


# ---- zip ----------------------------------------------------------------------------------
def test_zip_slip_blocked(ctx, tmp_path):
    bad = ctx["data_dir"] / "bad.zip"
    with zipfile.ZipFile(bad, "w") as zf:
        zf.writestr("ok.txt", "fine")
        zf.writestr("../evil.txt", "pwned")
    listing = readers.read_document(bad)
    assert any("zip-slip" in m.get("blocked", "") for m in listing["members"])
    dest = tmp_path / "out" / "x"
    with pytest.raises(DocumentError, match="zip-slip"):
        archive.safe_extract(bad, dest)
    assert not (tmp_path / "out" / "evil.txt").exists() and not (dest / "ok.txt").exists()


def test_zip_size_bomb_blocked_and_good_zip_extracts(ctx, tmp_path):
    bomb = ctx["data_dir"] / "bomb.zip"
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("zeros.bin", b"\0" * 5_000_000)
    with pytest.raises(DocumentError, match="limit"):
        archive.safe_extract(bomb, tmp_path / "b", max_total=1_000_000)
    good = ctx["data_dir"] / "good.zip"
    with zipfile.ZipFile(good, "w") as zf:
        zf.writestr("sub/a.txt", "hello")
    res = archive.safe_extract(good, tmp_path / "g")
    assert res["files"] == ["sub/a.txt"] and (tmp_path / "g" / "sub" / "a.txt").read_text() == "hello"


# ---- compare / convert / tools -----------------------------------------------------------------
def test_compare_text_and_tables(ctx):
    a = creators.create_csv(ctx, "a", {"rows": [["id", "v"], ["1", "x"], ["2", "y"]]})
    b = creators.create_csv(ctx, "b", {"rows": [["id", "v"], ["1", "x"], ["2", "z"], ["3", "w"]]})
    res = TOOL["doc_compare"](ctx, {"path_a": f"deliverable:{a['id']}", "path_b": f"deliverable:{b['id']}",
                                    "key_column": 0})
    t = res["tables"][0]
    assert t["cell_changes"] == [{"key": "2", "col": 1, "a": "y", "b": "z"}] and t["rows_added"] == ["3"]
    assert not res["text"]["identical"] and res["text"]["lines_added"] >= 1
    assert compare.text_diff("a\nb", "a\nb")["identical"]


def test_convert_routes(ctx, chart_png):
    word = creators.create_word(ctx, "src", _report(chart_png))
    pdf = convert.convert(ctx, _path(word), "pdf")
    back = readers.read_pdf(_path(pdf))
    assert TELUGU in back["text"] and pdf["validation"]["images"] >= 2
    md_src = ctx["data_dir"] / "in.md"
    md_src.write_text("# Title\n\n## Part\n\nText here.\n\n| a | b |\n|---|---|\n| 1 | 2 |\n", encoding="utf-8")
    docx = TOOL["doc_convert"](ctx, {"path": str(md_src), "to": "docx"})
    assert readers.read_docx(_path(docx))["tables"][0]["rows"] == [["a", "b"], ["1", "2"]]
    xlsx = creators.create_excel(ctx, "x", {"sheets": [{"name": "S", "rows": [["a", "b"], [1, 2]]}]})
    csv_rec = convert.convert(ctx, _path(xlsx), "csv")
    assert readers.read_document(_path(csv_rec))["tables"][0]["rows"] == [["a", "b"], ["1", "2"]]
    back_x = convert.convert(ctx, _path(csv_rec), "xlsx")
    assert readers.read_xlsx(_path(back_x))["tables"][0]["rows"] == [["a", "b"], ["1", "2"]]
    deck = creators.create_pptx(ctx, "d", {"title": "Deck", "slides": [{"title": "One", "bullets": [TELUGU]}]})
    assert TELUGU in readers.read_pdf(_path(convert.convert(ctx, _path(deck), "pdf")))["text"]
    with pytest.raises(DocumentError, match="not supported"):
        convert.convert(ctx, chart_png, "xlsx")


def test_tools_shape_and_handlers(ctx):
    names = [t["name"] for t in TOOLS]
    assert names == ["doc_read", "doc_extract_tables", "doc_compare", "doc_create_word", "doc_create_excel",
                     "doc_create_pptx", "doc_create_pdf", "doc_convert"]
    for t in TOOLS:
        assert t["description"] and t["parameters"]["type"] == "object" and callable(t["handler"])
    rec = TOOL["doc_create_pdf"](ctx, {"name": "t", "markdown": "# Hi\n\n| a | b |\n|---|---|\n| 1 | 2 |"})
    assert rec["validation"]["ok"]
    tables = TOOL["doc_extract_tables"](ctx, {"deliverable_id": rec["id"]})["tables"]
    assert tables[0]["rows"] == [["a", "b"], ["1", "2"]]
    batch = TOOL["doc_read"](ctx, {"paths": [rec["path"], "missing.pdf"]})
    assert batch["ok"] == 1 and batch["failed"] == 1
    assert "error" in TOOL["doc_create_excel"](ctx, {"sheets": []})
    assert "error" in TOOL["doc_create_word"](ctx, {"blocks": [{"type": "image", "path": "C:/Windows/win.ini"}]})
