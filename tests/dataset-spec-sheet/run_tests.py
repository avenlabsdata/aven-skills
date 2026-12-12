"""Tests for the dataset-spec-sheet builder. Local files only: no network, no Drive.

    python3 tests/dataset-spec-sheet/run_tests.py
"""
import copy
import json
import subprocess
import sys
import tempfile
from pathlib import Path

SKILL = Path(__file__).resolve().parents[2] / "plugins/customers/skills/dataset-spec-sheet"
BUILD = [sys.executable, str(SKILL / "scripts/build_doc.py")]
BRAND = json.loads((SKILL / "brand.json").read_text())
EXAMPLE = json.loads((SKILL / "references/example-content.json").read_text())
TMP = Path(tempfile.mkdtemp())
fails = []


def build(content, *more):
    """Run the builder on a content dict. Return (exit code, stdout, html or '')."""
    src, out = TMP / "content.json", TMP / "sheet.html"
    src.write_text(json.dumps(content))
    out.unlink(missing_ok=True)
    r = subprocess.run(BUILD + [str(src), "--out", str(out), "--no-logo-check", *more], capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr, out.read_text() if out.exists() else ""


def expect(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name)
    if not ok:
        fails.append(name)
        print("     " + detail[:400])


def edited(change):
    content = copy.deepcopy(EXAMPLE)
    change(content)
    return content


# the example builds, with every dataset, the brand and the logo
code, log, page = build(EXAMPLE)
brand = json.loads((SKILL / "brand.json").read_text())
expect("example builds", code == 0 and page, log)
expect("title and customer line", "Aven Labs Dataset Specs</h1>" in page and "Prepared for Customer A, December 2026" in page)
expect("datasets are numbered", "<h2>1. Multicam studio video</h2>" in page and "<h2>2. Handheld gripper manipulation</h2>" in page)
expect("brand colors, and no logo in the body", "<img" not in page and brand["dataset_heading_color"] in page)
expect("column names are in capitals", "<th>AVAILABLE VOLUME</th>" in page and "<th>Available volume</th>" not in page)
header = json.loads((TMP / "sheet.html.header.json").read_text())
kinds = [next(iter(r)) for r in header]
expect("header requests: table, logo, text", kinds[:3] == ["insertTable", "insertInlineImage", "insertText"]
       and header[1]["insertInlineImage"]["uri"] == brand["logo_url"] and header[2]["insertText"]["text"] == "AVEN LABS | DECEMBER 2026 | CONFIDENTIAL", str(kinds))
n = len("AVEN LABS | DECEMBER 2026 | CONFIDENTIAL")
expect("header requests: positions follow the text length", header[3]["updateTextStyle"]["range"]["endIndex"] == 4 + n
       and header[4]["updateParagraphStyle"]["range"] == {"segmentId": "HEADER_ID", "startIndex": 6 + n, "endIndex": 8 + n}, str(header[4]))
expect("facts label cell", '<td class="k">Frame rate</td><td>25 fps, constant</td>' in page)
expect("markdown link", '<a href="https://samples.example.com/multicam-studio/">Sample viewer</a>' in page)
expect("samples row spans the device columns", '<tr><td class="k">Samples</td><td colspan="2">Available upon request</td></tr>' in page)
expect("a Technical Specs table has the label column, other tables do not", '<td class="k">Resolution</td>' in page and '<td class="k">Partner 1</td>' not in page)
expect("nested list", "<li>On request:<ul><li>Face blurring</li>" in page)

# one dataset: no number in the heading
code, log, page = build(edited(lambda c: (c["datasets"].pop(), c.pop("summary"))))
expect("single dataset has no number", code == 0 and "<h2>Multicam studio video</h2>" in page, log)

# text is escaped
code, log, page = build(edited(lambda c: c["datasets"][0].update(description="Rates < 30 fps & **bold** text")))
expect("html is escaped, bold works", "Rates &lt; 30 fps &amp; <b>bold</b> text" in page, log)

# content problems stop the build
BAD = {
    "empty value": lambda c: c["datasets"][0]["blocks"][1]["rows"].__setitem__(0, ["Format", " "]),
    "placeholder TBD": lambda c: c["datasets"][0]["blocks"][1]["rows"].__setitem__(0, ["Format", "TBD"]),
    "placeholder brackets": lambda c: c["datasets"][0].update(description="Delivered to <bucket>."),
    "word before a number in a table": lambda c: c["datasets"][0]["blocks"][0]["rows"].__setitem__(0, ["Partner 1", "3 to 4", "190", "About 700"]),
    "wrong cell count": lambda c: c["datasets"][0]["blocks"][0]["rows"].append(["Partner 3", "4", "20"]),
    "specs facts without samples": lambda c: c["datasets"][0]["blocks"][1]["rows"].pop(),
    "specs table without samples": lambda c: c["datasets"][1]["blocks"][0]["rows"].pop(),
    "dataset without available metadata": lambda c: c["datasets"][1]["blocks"].pop(1),
    "dataset without delivery timing": lambda c: c["datasets"][1]["blocks"].pop(),
    "delivery timing is not the last block": lambda c: c["datasets"][0]["blocks"].insert(0, c["datasets"][0]["blocks"].pop()),
    "dataset without data type": lambda c: c["datasets"][0].pop("data_type"),
    "unknown data type": lambda c: c["datasets"][0].update(data_type="audio"),
    "dataset without technical specs": lambda c: c["datasets"][1]["blocks"].pop(0),
    "missing standard spec row": lambda c: c["datasets"][0]["blocks"][1]["rows"].pop(2),
    "standard spec label with other words": lambda c: c["datasets"][0]["blocks"][1]["rows"][7].__setitem__(0, "FPS"),
    "standard spec rows out of order": lambda c: c["datasets"][1]["blocks"][0]["rows"].insert(0, c["datasets"][1]["blocks"][0]["rows"].pop(2)),
    "extra spec row before a standard row": lambda c: c["datasets"][1]["blocks"][0]["rows"].insert(1, ["Operator", "One", "One"]),
    "unknown block type": lambda c: c["datasets"][0]["blocks"][0].update(type="chart"),
    "missing customer": lambda c: c.pop("customer"),
}
for name, change in BAD.items():
    code, log, page = build(edited(change))
    expect(f"stops on {name}", code == 1 and not page and "problem(s)" in log, log)

code, log, page = build(edited(lambda c: c["datasets"][0]["blocks"][1]["rows"].pop(2)))
expect("names the missing standard row", "'Technical Specs' for data type 'multicam-video': the standard row 'Synchronization' is missing" in log, log)
code, log, page = build(edited(lambda c: c["datasets"][0]["blocks"][1]["rows"][7].__setitem__(0, "frame  rate")))
expect("names the label to correct", "write the label 'frame  rate' as 'Frame rate'" in log, log)
code, log, page = build(edited(lambda c: c["datasets"][1]["blocks"][0]["rows"].insert(11, ["Operator ID", "Included", "Not included"])))
expect("an extra spec row after the standard rows builds", code == 0 and "Operator ID" in page, log)
code, log, page = build(edited(lambda c: (c["datasets"][0].update(data_type="other"), c["datasets"][0]["blocks"][1].update(rows=[["Sample rate", "48 kHz"], ["Samples", "Available upon request"]]))))
expect("data type 'other' has no standard rows", code == 0 and "Sample rate" in page, log)

# a forbidden name stops the build; a name inside another word does not
names = TMP / "names.txt"
names.write_text("Northwind Media\nAcme\n")
code, log, page = build(edited(lambda c: c["datasets"][0].update(description="Studio programs from northwind media.")), "--forbid", str(names))
expect("stops on forbidden name", code == 1 and "forbidden name 'Northwind Media'" in log, log)
code, log, page = build(edited(lambda c: c["datasets"][0].update(description="Programs from the Acmeville studio.")), "--forbid", str(names))
expect("name inside a word passes", code == 0, log)

# no logo URL: the doc builds without a logo and says so
plain = TMP / "brand.json"
plain.write_text(json.dumps(dict(brand, logo_url="")))
code, log, page = build(EXAMPLE, "--brand", str(plain))
header = json.loads((TMP / "sheet.html.header.json").read_text())
expect("no logo url: header has the text and no image", code == 0 and "no logo" in log
       and not any("insertInlineImage" in r for r in header) and any("insertText" in r for r in header), log)

# --- review script ---
REVIEW = [sys.executable, str(SKILL / "scripts/review_doc.py")]


def review(content=None, markdown=None, *more):
    """Run the review on a content dict or on Markdown text. Return (exit code, output)."""
    if markdown is None:
        src = TMP / "review.json"
        src.write_text(json.dumps(content))
        cmd = REVIEW + [str(src), *more]
    else:
        src = TMP / "review.md"
        src.write_text(markdown)
        cmd = REVIEW + ["--markdown", str(src), *more]
    r = subprocess.run(cmd, capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


def with_table(columns, rows, title="Available Hours"):
    return edited(lambda c: c["datasets"][0]["blocks"].__setitem__(0, {"type": "table", "title": title, "columns": columns, "rows": rows}))


NOW = ["--today", "2026-12"]  # the example is dated December 2026
code, log = review(EXAMPLE, None, "--forbid", str(names), *NOW)
expect("review: example is clean", code == 0 and "0 error(s), 0 to review" in log, log)
expect("review: says the customer and the date", "prepared for 'Customer A', dated 'December 2026'" in log, log)
code, log = review(EXAMPLE, None, "--customer", "Customer B", *NOW)
expect("review: wrong customer", code == 1 and "prepared for 'Customer A', not for 'Customer B'" in log, log)
code, log = review(EXAMPLE, None, "--customer", "customer a", "--today", "2027-02")
expect("review: right customer, old date", code == 0 and "The date is" not in log and "This month is February 2027" in log, log)
code, log = review(edited(lambda c: c.update(date="Dec 2026")), None, *NOW)
expect("review: short month", "is not a full month and a year" in log and "This month" not in log, log)
others = TMP / "customers.txt"
others.write_text("Customer A\nGlobex\n")
leftover = edited(lambda c: c["datasets"][0]["blocks"][3].update(paragraphs=["Final volumes can change with Globex's requirements."]))
code, log = review(leftover, None, "--other-customers", str(others), *NOW)
expect("review: name of another customer", code == 1 and "another customer, 'Globex'" in log and "'Customer A', is in" not in log, log)
code, log = review(None, "# Spec Sheet\n\n##### Prepared for Customer A, December 2026\n", "--customer", "Customer A", *NOW)
expect("review: customer line in a Google Doc", code == 0 and "prepared for 'Customer A'" in log, log)
code, log = review(None, "# Spec Sheet\n\nText.\n", *NOW)
expect("review: no customer line", "the customer and the date were not checked" in log, log)
code, log = review(EXAMPLE)
expect("review: says when names were not checked", "partner names were not checked" in log, log)

code, log = review(with_table(["Sport", "Court-hours", "Camera-hours"],
                              [["Padel", "12,578", "~24,800"], ["Pickleball", "10,751", "~21,000"], ["Total", "23,329", "~45,800"]]))
expect("review: correct totals pass, rounded values included", code == 0 and "ERROR" not in log, log)
code, log = review(with_table(["Sport", "Court-hours"], [["Padel", "12,578"], ["Pickleball", "10,751"], ["Total", "24,329"]]))
expect("review: wrong total row", code == 1 and "rows add to 23,329, the total row says 24,329" in log, log)
code, log = review(with_table(["Tier", "Movies (titles / hours)", "Shows (titles / hours)", "Total (titles / hours)"],
                              [["Tier 1", "713 / 1,247", "82 / 4,563", "795 / 5,810"], ["Tier 2", "919 / 1,687", "196 / 9,404", "1,143 / 11,114"]]))
expect("review: wrong total column, two numbers in a cell", "row 'Tier 2' (number 1 in each cell)" in log and "add to 1,115" in log and "Tier 1" not in log, log)
code, log = review(with_table(["Language", "Works", "Film hours", "Series hours", "Total"],
                              [["A", "96", "44", "6,620", "6,664"], ["B", "66", "311", "4,892", "5,203"], ["C", "2,057", "2,502", "631", "3,250"]]))
expect("review: total column ignores the count column", "row 'C': 'Film hours' + 'Series hours' add to 3,133" in log and "row 'A'" not in log, log)
code, log = review(with_table(["Task", "Share of hours"], [["Bedroom", "54%"], ["Kitchen", "21%"], ["Desk", "13%"]]))
expect("review: shares do not add to 100%", code == 1 and "adds to 88%" in log, log)

good_price = edited(lambda c: c["summary"]["rows"].__setitem__(0, ["1. Multicam studio video", "~1,550 camera-hours and 247 program hours", "$1.75 / camera-min", "~$188,685", "1 week"]))
code, log = review(good_price)
expect("review: price per minute times hours passes", code == 0 and "ERROR" not in log, log)
bad_price = edited(lambda c: c["summary"]["rows"].__setitem__(0, ["1. Multicam studio video", "~1,100 camera-hours", "$95 / camera-hour", "~$140,500", "1 week"]))
code, log = review(bad_price)
expect("review: price times volume is wrong", code == 1 and "gives $104,500" in log and "$140,500" in log, log)

code, log = review(edited(lambda c: c["summary"]["rows"].reverse()))
expect("review: summary order differs from datasets", code == 1 and "do not match the dataset headings" in log, log)
code, log = review(edited(lambda c: c["datasets"][0]["blocks"][2].update(title="Available Hours")))
expect("review: repeated heading", "heading 'Available Hours' is used two times" in log, log)
leaky = edited(lambda c: c["datasets"][0].update(description="Programs from Northwind Media, stored at s3://internal-raw/northwind/. See the audit."))
code, log = review(leaky, None, "--forbid", str(names))
expect("review: partner name, bucket path and review word", code == 1 and "partner name 'Northwind Media'" in log and "bucket path: s3://internal-raw/northwind/" in log
       and "internal review word" in log, log)

code, log = review(EXAMPLE, None, "--title", "[Customer A] Aven Labs Dataset Specs - December 2026")
expect("review: standard doc title passes", "doc title" not in log, log)
code, log = review(EXAMPLE, None, "--title", "Customer A dataset descriptions")
expect("review: doc title does not follow the standard", "does not follow the standard: [<Customer>] Aven Labs Dataset Specs - <Month YYYY>" in log, log)
code, log = review(EXAMPLE, None, "--title", "[Customer B] Aven Labs Dataset Specs - November 2026")
expect("review: doc title has another customer and date", code == 1 and "the doc title is for 'Customer B'" in log and "the date 'November 2026'" in log, log)
code, log = review(edited(lambda c: c["datasets"][1]["blocks"][0]["rows"].insert(11, ["Operator ID", "Included", "Not included"])))
expect("review: lists a spec row that is not in the standard", code == 0 and "the row 'Operator ID' is not in the standard rows for 'handheld-gripper'" in log, log)
code, log = review(edited(lambda c: c["datasets"][0]["blocks"][1]["rows"].pop(2)))
expect("review: missing standard spec row is an error", code == 1 and "the standard row 'Synchronization' is missing" in log, log)
schema = edited(lambda c: c["datasets"][1]["blocks"].append({"type": "table", "title": "Delivery File Structure", "columns": ["Path", "Contents"], "rows": [["manifest.parquet", "One row per episode"]]}))
code, log = review(schema)
expect("review: heading for a delivery schema", "the heading 'Delivery File Structure' is for a delivery schema" in log, log)
claim = edited(lambda c: c["datasets"][0]["blocks"][0].update(note="Hours are measured on the files we hold today."))
code, log = review(claim, None, "--forbid", str(names))
expect("review: claim about how a number was obtained", "claim about how a number was obtained: Hours are measured on the files we hold today" in log, log)

# the Markdown that Drive returns: escapes, bold marks, an empty first row, a numbered heading
DRIVE_MD = """# Spec Sheet

1.  ## Sports

### Available Hours

|  |  |  |
| :-: | :-: | :-: |
| \\*\\*Sport\\*\\* | \\*\\*Court-hours\\*\\* | \\*\\*Camera-hours\\*\\* |
| Padel | 12,578 | \\\\\\~24,800 |
| Pickleball | 10,751 | \\\\\\~21,000 |
| \\*\\*Total\\*\\* | \\*\\*23,329\\*\\* | \\*\\*\\\\\\~58,300\\*\\* |
"""
code, log = review(None, DRIVE_MD, *NOW)
expect("review: reads the Markdown of a Google Doc", code == 1 and "Available Hours: column 'Camera-hours': rows add to 45,800, the total row says 58,300" in log
       and "Court-hours" not in log, log)

SPECS_MD = """## Gripper data

### Technical Specs

| Spec | Device 1 | Device 2 |
| :-- | :-- | :-- |
| Cameras per episode | 3 | 6 |
| Resolution | 1280 x 720 | 1280 x 720 |
| Frame rate | 30 fps | 30 fps |
| Typical episode length | 2 minutes | 4 minutes |
| Gripper pose (6-DoF) | Every frame | Every frame |
| Gripper opening | In meters | In meters |
| IMU | Not included | Not included |
| Operator ID | Included | Included |
| Samples | Available upon request | |
"""
code, log = review(None, SPECS_MD, *NOW)
expect("review: finds the data type of a Google Doc table and its missing rows", "data type 'handheld-gripper'" in log and "the standard row 'Video format' is missing" in log
       and "the row 'Operator ID' is not in the standard rows" in log and "'Spec'" not in log, log)

# --- format fix script ---
FIX = [sys.executable, str(SKILL / "scripts/fix_format.py")]


def color(hex_color):
    return {"color": {"rgbColor": {k: int(hex_color[i:i + 2], 16) / 255 for k, i in (("red", 1), ("green", 3), ("blue", 5))}}}


def run_of(text, start, font, size, hex_color, **more):
    return {"startIndex": start, "endIndex": start + len(text), "textRun": {"content": text, "textStyle": {
        "weightedFontFamily": {"fontFamily": font, "weight": 400}, "fontSize": {"magnitude": size, "unit": "PT"}, "foregroundColor": color(hex_color), **more}}}


def heading_weight(kind, font):
    """The bold and weight of a heading run, as brand.json sets them. Body text has no weight."""
    if kind == "NORMAL_TEXT":
        return {"bold": False}
    w = BRAND["heading_weights"][int(kind[-1]) - 1]
    return {"bold": True} if w >= 700 else {"bold": False, "weightedFontFamily": {"fontFamily": font, "weight": w}}


def para(kind, text, start, font, size, hex_color, **style):
    return {"startIndex": start, "endIndex": start + len(text), "paragraph": {"elements": [run_of(text, start, font, size, hex_color, **heading_weight(kind, font))],
                                                                             "paragraphStyle": {"namedStyleType": kind, **style}}}


def doc_json(heading_color, header_fill, body_font, side_border, margin=None):
    """A small read_doc result: a dataset heading, a block heading, a table with a header row, a paragraph, and a page header."""
    pt = lambda n: {"magnitude": n, "unit": "PT"}
    def cell(text, start, fill, bold):
        style = {"backgroundColor": color(fill) if fill else {}, "borderLeft": {"width": pt(side_border)}, "borderRight": {"width": pt(0)}, "borderTop": {"width": pt(0)}}
        style["borderBottom"] = {"width": pt(0.75 if bold else 1), "color": color(brand["table_border_color" if bold else "table_end_rule"])}  # the fixture has a header row and a last row
        if bold and not text.startswith("Spec") and not side_border:  # a light line divides the columns of the header row
            style["borderLeft"] = {"width": pt(0.75), "color": color(brand["table_header_divider"])}
        return {"startIndex": start - 1, "content": [{"startIndex": start, "endIndex": start + len(text), "paragraph": {
            "elements": [run_of(text, start, brand["font"], brand["table_header_size_pt"] if bold else 10, brand["table_header_text"] if bold else brand["text_color"], bold=bold)],
            "paragraphStyle": {"namedStyleType": "NORMAL_TEXT"}}}], "tableCellStyle": style}
    margin = brand["page_margin_pt"] if margin is None else margin
    text_width = 612 - 2 * margin
    page = {"pageSize": {"width": pt(612)}, "marginLeft": pt(margin), "marginRight": pt(margin), "marginBottom": pt(brand["page_margin_bottom_pt"])}
    table = {"startIndex": 40, "table": {"rows": 2, "columns": 3, "tableStyle": {"tableColumnProperties": [{"width": pt(text_width / 3)}] * 3}, "tableRows": [
        {"startIndex": 41, "endIndex": 58, "tableRowStyle": {"tableHeader": True, "preventOverflow": True}, "tableCells": [cell("Spec\n", 43, header_fill, True), cell("One\n", 49, header_fill, True), cell("Two\n", 54, header_fill, True)]},
        {"startIndex": 58, "endIndex": 73, "tableRowStyle": {"preventOverflow": True}, "tableCells": [cell("Rate\n", 60, None, False), cell("30\n", 66, None, False), cell("60\n", 70, None, False)]}]}}
    body = [para("HEADING_2", "1. Dataset\n", 1, brand["heading_font"], 15, heading_color),
            para("HEADING_3", "Available Hours\n", 20, brand["heading_font"], 11, brand["subheading_color"], spaceAbove=pt(14), spaceBelow=pt(4)),
            table, para("NORMAL_TEXT", "Body text.\n", 80, body_font, 10, brand["text_color"])]
    header = {"h1": {"content": [para("NORMAL_TEXT", brand["header_text"].replace("{date}", "DECEMBER 2026") + "\n", 0, brand["heading_font"], 10, brand["muted_color"])]}}
    return {"content": {"revisionId": "rev-1", "tabs": [{"documentTab": {"body": {"content": body}, "headers": header, "documentStyle": page, "namedStyles": {"styles": []}}}]}}


def fix(doc):
    src, out = TMP / "doc.json", TMP / "fixes.json"
    src.write_text(json.dumps(doc))
    r = subprocess.run(FIX + [str(src), "--out", str(out)], capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr, json.loads(out.read_text())


code, log, fixes = fix(doc_json(brand["dataset_heading_color"], brand["table_header_fill"], brand["font"], 0))
expect("format: a correct doc needs no change", code == 0 and fixes["requests"] == [] and fixes["revisionId"] == "rev-1", log)
code, log, fixes = fix(doc_json("#000000", "#111827", "Comic Sans MS", 1))
kinds = sorted({next(iter(r)) for r in fixes["requests"]})
expect("format: finds the changed heading, fill, font and borders", code == 2 and "heading 2 text: foregroundColor" in log and "table header row: fill" in log
       and "normal text text: weightedFontFamily" in log and "borders at the sides" in log, log)
expect("format: requests change style only", kinds == ["updateTableCellStyle", "updateTextStyle"], str(kinds))
heading = next(r["updateTextStyle"] for r in fixes["requests"] if "updateTextStyle" in r and r["updateTextStyle"]["range"]["startIndex"] == 1)
expect("format: heading goes back to the brand color", heading["fields"] == "foregroundColor" and abs(heading["textStyle"]["foregroundColor"]["color"]["rgbColor"]["blue"] - int(brand["dataset_heading_color"][5:7], 16) / 255) < 0.01, str(heading))
code, log, fixes = fix(doc_json(brand["dataset_heading_color"], brand["table_header_fill"], brand["font"], 0, margin=72))
margins = [r for r in fixes["requests"] if "updateDocumentStyle" in r]
columns = [r["updateTableColumnProperties"] for r in fixes["requests"] if "updateTableColumnProperties" in r]
expect("format: sets the page margins and makes the table as wide as the text area", code == 2 and len(margins) == 1 and len(columns) == 1
       and columns[0]["columnIndices"] == [0, 1, 2] and abs(columns[0]["tableColumnProperties"]["width"]["magnitude"] - (612 - 2 * brand["page_margin_pt"]) / 3) < 0.01, log)
specs = json.loads(json.dumps(doc_json(brand["dataset_heading_color"], brand["table_header_fill"], brand["font"], 0)).replace("Available Hours", "Technical Specs"))
code, log, fixes = fix(specs)
expect("format: a Technical Specs table with a header row gets the label column", code == 2 and "label column: fill (for example: Spec)" in log, log)
no_header = doc_json(brand["dataset_heading_color"], brand["table_header_fill"], brand["font"], 0)
no_header["content"]["tabs"][0]["documentTab"]["headers"] = {}
code, log, fixes = fix(no_header)
expect("format: says when the page header is missing", code == 2 and "NOT CORRECTED: the page header" in log and fixes["requests"] == [], log)
no_date = json.loads(json.dumps(doc_json(brand["dataset_heading_color"], brand["table_header_fill"], brand["font"], 0)).replace("AVEN LABS | DECEMBER 2026 | CONFIDENTIAL", "AVEN LABS | CONFIDENTIAL"))
code, log, fixes = fix(no_date)
expect("format: says when the page header has no date", code == 2 and "NOT CORRECTED: the page header" in log, log)
no_divider = doc_json(brand["dataset_heading_color"], brand["table_header_fill"], brand["font"], 0)
for cell_ in no_divider["content"]["tabs"][0]["documentTab"]["body"]["content"][2]["table"]["tableRows"][0]["tableCells"]:
    cell_["tableCellStyle"]["borderLeft"] = {"width": {"magnitude": 0, "unit": "PT"}}
code, log, fixes = fix(no_divider)
expect("format: adds the lines between the columns of the header row", code == 2 and "lines between the columns" in log and len(fixes["requests"]) == 1, log)
no_end = doc_json(brand["dataset_heading_color"], brand["table_header_fill"], brand["font"], 0)
for cell_ in no_end["content"]["tabs"][0]["documentTab"]["body"]["content"][2]["table"]["tableRows"][-1]["tableCells"]:
    cell_["tableCellStyle"]["borderBottom"] = {"width": {"magnitude": 0.75, "unit": "PT"}, "color": color(brand["table_border_color"])}
code, log, fixes = fix(no_end)
expect("format: adds the line below the last row of a table", code == 2 and "line below the last row" in log and len(fixes["requests"]) == 1, log)
gray_lines = doc_json(brand["dataset_heading_color"], brand["table_header_fill"], brand["font"], 0)
for cell_ in gray_lines["content"]["tabs"][0]["documentTab"]["body"]["content"][2]["table"]["tableRows"][0]["tableCells"]:
    cell_["tableCellStyle"]["borderBottom"] = {"width": {"magnitude": 0.75, "unit": "PT"}, "color": color("#9ca3af")}
code, log, fixes = fix(gray_lines)
expect("format: corrects the color of the lines between the rows", code == 2 and "lines between the rows" in log and len(fixes["requests"]) == 2, log)
# a Technical Specs table with columns of equal width gets the label column width; an adjusted table keeps its widths
code, log, fixes = fix(specs)
widths = {tuple(r["updateTableColumnProperties"]["columnIndices"]): r["updateTableColumnProperties"]["tableColumnProperties"]["width"]["magnitude"]
          for r in fixes["requests"] if "updateTableColumnProperties" in r}
text_width = 612 - 2 * brand["page_margin_pt"]
expect("format: sets the label column width on a table with equal columns", abs(widths.get((0,), 0) - text_width * brand["facts_label_width_pct"] / 100) < 0.1
       and abs(widths.get((1, 2), 0) - text_width * (100 - brand["facts_label_width_pct"]) / 200) < 0.1, str(widths))
adjusted = json.loads(json.dumps(specs))
columns = adjusted["content"]["tabs"][0]["documentTab"]["body"]["content"][2]["table"]["tableStyle"]["tableColumnProperties"]
for column, share in zip(columns, (0.4, 0.3, 0.3)):
    column["width"] = {"magnitude": text_width * share, "unit": "PT"}
code, log, fixes = fix(adjusted)
expect("format: keeps the widths of a table that a person adjusted", not any("updateTableColumnProperties" in r for r in fixes["requests"]), log)
# a link has the link color and an underline
linked = doc_json(brand["dataset_heading_color"], brand["table_header_fill"], brand["font"], 0)
run = linked["content"]["tabs"][0]["documentTab"]["body"]["content"][3]["paragraph"]["elements"][0]["textRun"]["textStyle"]
run.update(link={"url": "https://example.com/"}, foregroundColor=color("#1155cc"), underline=True)
code, log, fixes = fix(linked)
expect("format: gives a link the link color", code == 2 and "foregroundColor" in log and len(fixes["requests"]) == 1
       and abs(fixes["requests"][0]["updateTextStyle"]["textStyle"]["foregroundColor"]["color"]["rgbColor"]["red"] - int(brand["link_color"][1:3], 16) / 255) < 0.01, log)
run.update(foregroundColor=color(brand["link_color"]))
code, log, fixes = fix(linked)
expect("format: a link in the link color needs no change", code == 0 and fixes["requests"] == [], log)
# a row that can split between two pages gets the setting that keeps it on one page
splits = doc_json(brand["dataset_heading_color"], brand["table_header_fill"], brand["font"], 0)
splits["content"]["tabs"][0]["documentTab"]["body"]["content"][2]["table"]["tableRows"][1]["tableRowStyle"] = {}
code, log, fixes = fix(splits)
expect("format: keeps each table row on one page", code == 2 and "split between two pages" in log
       and [next(iter(r)) for r in fixes["requests"]] == ["updateTableRowStyle"], log)
# the text of a real Google Doc, as the Drive tool returns it: a multi-camera Technical Specs table with no header row
DRIVE_DOC = (Path(__file__).parent / "fixtures" / "drive_doc.md").read_text()
code, log = review(None, DRIVE_DOC, "--customer", "Customer A", "--title", "[Customer A] Aven Labs Dataset Specs - December 2026", *NOW)
expect("review: finds the multi-camera data type in a Google Doc and keeps its first row", code == 0 and "not in the standard" not in log
       and "data type" not in log, log)
code, log = review(None, DRIVE_DOC.replace("\\~700", "About 700"), "--customer", "Customer A", *NOW)
expect("review: a word before a number in a table of a Google Doc", "write '~' before a number that is not exact, not a word: 'About 700'" in log, log)
# the date in the page header is the date of the "Prepared for" line
dated = doc_json(brand["dataset_heading_color"], brand["table_header_fill"], brand["font"], 0)
dated["content"]["tabs"][0]["documentTab"]["body"]["content"].append(para("NORMAL_TEXT", "Prepared for Customer A, November 2026\n", 100, brand["font"], 10, brand["muted_color"]))
code, log, fixes = fix(dated)
expect("format: says when the header date is not the date of the doc", "does not have the date of the doc (November 2026)" in log, log)
dated["content"]["tabs"][0]["documentTab"]["body"]["content"][-1] = para("NORMAL_TEXT", "Prepared for Customer A, December 2026\n", 100, brand["font"], 10, brand["muted_color"])
code, log, fixes = fix(dated)
expect("format: a header with the date of the doc is correct", code == 0 and "NOT CORRECTED" not in log, log)
# each "To be confirmed" has a highlight, so that a person finds it before the doc goes out
code, log, page = build(edited(lambda c: c["datasets"][0]["blocks"][-1].update(paragraphs=["The delivery time is to be confirmed."])))
expect("build: an open value has the highlight", code == 0 and 'to be confirmed</span>' in page and f"span.o{{background-color:{BRAND['open_value_highlight']}}}" in page, log)
good = lambda: doc_json(brand["dataset_heading_color"], brand["table_header_fill"], brand["font"], 0)
body_of = lambda d: d["content"]["tabs"][0]["documentTab"]["body"]["content"]
shade = {"backgroundColor": color(brand["open_value_highlight"])}
plain = good()
body_of(plain)[-1] = para("NORMAL_TEXT", "Size: To be confirmed.\n", 80, brand["font"], 10, brand["text_color"])
code, log, fixes = fix(plain)
got = fixes["requests"][0]["updateTextStyle"] if fixes["requests"] else {}
expect("format: gives an open value the highlight", code == 2 and len(fixes["requests"]) == 1 and got["range"] == {"startIndex": 86, "endIndex": 101}
       and got["fields"] == "backgroundColor" and "open value: highlight" in log, log + str(fixes["requests"]))
lit = good()
body_of(lit)[-1] = {"startIndex": 80, "endIndex": 102, "paragraph": {"paragraphStyle": {"namedStyleType": "NORMAL_TEXT"}, "elements": [
    run_of("Size: ", 80, brand["font"], 10, brand["text_color"], bold=False), run_of("To be confirmed", 86, brand["font"], 10, brand["text_color"], bold=False, **shade),
    run_of(".\n", 101, brand["font"], 10, brand["text_color"], bold=False)]}}
code, log, fixes = fix(lit)
expect("format: an open value with the highlight needs no change", code == 0 and fixes["requests"] == [], log)
stale = good()
body_of(stale)[-1] = {"startIndex": 80, "endIndex": 88, "paragraph": {"paragraphStyle": {"namedStyleType": "NORMAL_TEXT"}, "elements": [
    run_of("25 fps.\n", 80, brand["font"], 10, brand["text_color"], bold=False, **shade)]}}
code, log, fixes = fix(stale)
got = fixes["requests"][0]["updateTextStyle"] if fixes["requests"] else {}
expect("format: removes the highlight from a value that is not open", code == 2 and got.get("textStyle") == {} and got.get("fields") == "backgroundColor"
       and got["range"] == {"startIndex": 80, "endIndex": 87}, log + str(fixes["requests"]))
# an entry of the dataset catalog in Notion becomes a dataset for the content file
CATALOG = [sys.executable, str(SKILL / "scripts/catalog_entry.py")]
ENTRY = json.loads((Path(__file__).parent / "fixtures" / "catalog_entry.txt").read_text())


def catalog(entry, *more):
    """Run the converter on a fetched entry. Return (exit code, output, result or None)."""
    src, out = TMP / "entry.txt", TMP / "dataset.json"
    src.write_text(json.dumps(entry))
    out.unlink(missing_ok=True)
    r = subprocess.run(CATALOG + [str(src), "--out", str(out), "--today", "2026-12-11", *more], capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr, json.loads(out.read_text()) if out.exists() else None


def entry_with(old, new):
    return dict(ENTRY, text=ENTRY["text"].replace(old, new))


code, log, got = catalog(ENTRY)
specs = got["dataset"]["blocks"][0] if got else {}
expect("catalog: converts an Approved entry", code == 0 and got["dataset"]["name"] == "Multicam studio video" and got["dataset"]["data_type"] == "multicam-video"
       and specs.get("type") == "facts" and specs["rows"][0] == ["Cameras per scene", "3 to 5"] and specs["rows"][-1] == ["Samples", "Available upon request"]
       and got["warnings"] == [], log)
expect("catalog: gives the volume apart from the dataset, with no escape", got["volume"] == {"text": "~1,100 camera-hours", "as_of": "2026-12-11"}
       and "confirm" in log and "1,100" not in json.dumps(got["dataset"]), log)
expect("catalog: never copies the internal notes", "Northwind" not in json.dumps(got) and "ingest report" not in json.dumps(got), json.dumps(got)[:200])
expect("catalog: keeps the nested list of the metadata", got["dataset"]["blocks"][1]["items"][-1] == {"text": "On request:", "items": ["Face blurring", "Conversion to a preferred delivery format"]}
       and got["dataset"]["blocks"][1]["intro"] == "With each file, we provide:", str(got["dataset"]["blocks"][1]))
full = dict(got["dataset"], blocks=got["dataset"]["blocks"] + [{"type": "text", "title": "Availability and Delivery Timing", "paragraphs": ["The delivery time is to be confirmed."]}])
code, log, page = build({"customer": "Customer A", "date": "December 2026", "datasets": [full]})
expect("catalog: the dataset builds when the timing block is added", code == 0 and "<h2>Multicam studio video</h2>" in page, log)
code, log, got = catalog(entry_with('"Status":"Approved"', '"Status":"Approved","Partners":"[\\"Harbor Studios\\",\\"Northwind Media\\"]"'))
expect("catalog: gives the partners apart from the dataset, for the list of names that a doc must not have",
       code == 0 and got["partners"] == ["Harbor Studios", "Northwind Media"] and "Harbor" not in json.dumps(got["dataset"]) and "--forbid" in log, log)
code, log, got = catalog(entry_with('"Status":"Approved"', '"Status":"Draft"'))
expect("catalog: stops on an entry that is not Approved", code == 1 and got is None and "not 'Approved'" in log, log)
code, log, got = catalog(entry_with('"Status":"Approved"', '"Status":"Draft"'), "--allow-draft")
expect("catalog: uses a draft entry only on request, with a warning", code == 0 and any("not 'Approved'" in w for w in got["warnings"]), log)
code, log, got = catalog(entry_with('"date:Last reviewed:start":"2026-12-11"', '"date:Last reviewed:start":"2026-06-01"'))
expect("catalog: warns when the entry is old", code == 0 and any("193 days ago" in w for w in got["warnings"]), log)
code, log, got = catalog(entry_with("## Available Metadata", "## Metadata"))
expect("catalog: stops when a section is missing", code == 1 and "no section 'Available Metadata'" in log, log)
code, log, got = catalog(entry_with("| Camera movement | Static positions. Some cameras pan and zoom. |\n", ""))
expect("catalog: warns when a standard row is missing", code == 0 and any("Camera movement" in w for w in got["warnings"]), log)
# a dataset that is not in the catalog becomes a Draft entry, and the entry reads back as the same dataset
NEW_ENTRY = [sys.executable, str(SKILL / "scripts/new_entry.py")]


def new_entry(dataset, *more):
    """Run new_entry.py on a dataset. Return (exit code, output, entry or None)."""
    src, out = TMP / "for_entry.json", TMP / "entry.json"
    src.write_text(json.dumps({"dataset": dataset}))
    out.unlink(missing_ok=True)
    r = subprocess.run(NEW_ENTRY + [str(src), "--out", str(out), "--today", "2026-12-11", *more], capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr, json.loads(out.read_text()) if out.exists() else None


code, log, got = catalog(ENTRY)
source = dict(got["dataset"], blocks=[{"type": "table", "title": "Available Hours", "columns": ["Source", "Hours", "Price"], "rows": [["Partner 1", "190", "$95 / hour"]]}]
              + got["dataset"]["blocks"] + [{"type": "text", "title": "Availability and Delivery Timing", "paragraphs": ["We deliver to Customer A in 2 weeks."]}])
source["blocks"][1]["rows"][-1] = ["Samples", "[Viewer](https://samples.example.com/a/)"]
code, log, entry = new_entry(source, "--source", "the sample set", "--volume", "~1,100 camera-hours", "--volume-as-of", "2026-12-01")
text = entry["content"] if entry else ""
expect("new entry: makes a Draft entry with the five headings", code == 0 and entry["properties"]["Status"] == "Draft"
       and entry["properties"]["Dataset"] == "Multicam studio video" and entry["properties"]["Data type"] == "multicam-video"
       and all(f"## {h}" in text for h in ("Description", "Technical Specs", "Available Metadata", "Samples", "Internal notes")), log)
expect("new entry: has no price, no delivery time, no customer name and no sample link", "$95" not in text and "Customer A" not in text
       and "2 weeks" not in text and "samples.example.com" not in text and "Available upon request" in text, text[-600:])
expect("new entry: has no partner and no approval", "Partners" not in entry["properties"] and "The field Partners is empty" in text, str(entry["properties"]))
expect("new entry: has the volume with its date", entry["properties"]["Current volume"] == "~1,100 camera-hours"
       and entry["properties"]["date:Volume as of:start"] == "2026-12-01", str(entry["properties"]))
page = {"text": "<properties>\n" + json.dumps(entry["properties"]) + "\n</properties>\n<content>\n" + text + "\n</content>"}
code, log, back = catalog(page, "--allow-draft")
expect("new entry: the entry reads back as the same dataset", code == 0 and back["dataset"]["description"] == got["dataset"]["description"]
       and back["dataset"]["blocks"][0]["rows"][:-1] == got["dataset"]["blocks"][0]["rows"][:-1]
       and back["dataset"]["blocks"][1]["items"] == got["dataset"]["blocks"][1]["items"], log)
code, log, entry = new_entry(dict(source, blocks=source["blocks"][:1]))
expect("new entry: stops when the dataset has no Technical Specs block", code == 1 and entry is None and "Technical Specs" in log, log)
code, log, entry = new_entry(source, "--volume", "~1,100 camera-hours")
expect("new entry: stops when a volume has no date", code == 1 and "--volume-as-of" in log, log)
# a breakdown table of the catalog goes into the dataset, into a new entry, and through the sync
BREAKDOWN = ("## Breakdown by Setting\n\n| Setting | Share of hours |\n| --- | --- |\n| Industrial | 60% |\n| Residential | 40% |\n\n"
             "The shares are by hours, for all the data.\n\n## Available Metadata")
with_breakdown = entry_with("## Available Metadata", BREAKDOWN)
code, log, got = catalog(with_breakdown)
blocks = got["dataset"]["blocks"] if got else []
expect("breakdown: a section 'Breakdown ...' of the entry becomes a table block after Technical Specs", code == 0 and len(blocks) == 3
       and blocks[1] == {"type": "table", "title": "Breakdown by Setting", "columns": ["Setting", "Share of hours"],
                         "rows": [["Industrial", "60%"], ["Residential", "40%"]], "note": "The shares are by hours, for all the data."}
       and got["warnings"] == [], log + str(blocks[1:2]))
full = dict(got["dataset"], blocks=blocks + [{"type": "text", "title": "Availability and Delivery Timing", "paragraphs": ["The delivery time is to be confirmed."]}])
code, log, page = build({"customer": "Customer A", "date": "December 2026", "datasets": [full]})
expect("breakdown: the builder shows the table and its note", code == 0 and "Breakdown by Setting</h3>" in page and "for all the data" in page, log)
code, log, got2 = catalog(entry_with("## Available Metadata", BREAKDOWN.replace("The shares are by hours, for all the data.\n\n", "")))
expect("breakdown: warns when a breakdown table does not say what the shares cover", code == 0
       and any("what the shares cover" in w for w in got2["warnings"]), log)
BY_SOURCE = ("## Technical Specs by Source\n\n| Source | Camera | Resolution |\n| --- | --- | --- |\n| Source 1 | Head-mounted | 1920 x 1080 |\n\n## Available Metadata")
code, log, got3 = catalog(entry_with("## Available Metadata", BY_SOURCE))
expect("extra table: a section 'Technical Specs by Source' becomes a table block, with no warning", code == 0 and got3["warnings"] == []
       and got3["dataset"]["blocks"][1] == {"type": "table", "title": "Technical Specs by Source", "columns": ["Source", "Camera", "Resolution"],
                                             "rows": [["Source 1", "Head-mounted", "1920 x 1080"]]}
       and got3["dataset"]["blocks"][0]["title"] == "Technical Specs", log)
code, log, entry = new_entry(got["dataset"])
page = {"text": "<properties>\n" + json.dumps(entry["properties"]) + "\n</properties>\n<content>\n" + entry["content"] + "\n</content>"}
code, log, back = catalog(page, "--allow-draft")
expect("breakdown: a new entry keeps the breakdown table and reads back the same", code == 0 and back["dataset"]["blocks"][1] == blocks[1], log)
# open-world video can leave out the rows Languages and Dubbing. Scripted video cannot.
no_speech = "| Languages | To be confirmed |\n| Dubbing | No |\n"
code, log, got = catalog(entry_with(no_speech, ""))
expect("content kind: an entry with no content kind must have the rows Languages and Dubbing", code == 0
       and any("Languages" in w for w in got["warnings"]) and any("Dubbing" in w for w in got["warnings"]), log)
code, log, got = catalog(entry_with(no_speech, "").copy() | {"text": entry_with(no_speech, "")["text"].replace('"Status":"Approved"', '"Status":"Approved","Content kind":"scripted"')})
expect("content kind: a scripted entry must have the rows Languages and Dubbing", code == 0 and any("Languages" in w for w in got["warnings"])
       and got["dataset"]["content_kind"] == "scripted", log)
open_entry = dict(ENTRY, text=entry_with(no_speech, "")["text"].replace('"Status":"Approved"', '"Status":"Approved","Content kind":"open-world"'))
code, log, got = catalog(open_entry)
expect("content kind: an open-world entry can leave out the rows Languages and Dubbing", code == 0 and got["warnings"] == []
       and got["dataset"]["content_kind"] == "open-world", log)
full = dict(got["dataset"], blocks=got["dataset"]["blocks"] + [{"type": "text", "title": "Availability and Delivery Timing", "paragraphs": ["The delivery time is to be confirmed."]}])
code, log, page = build({"customer": "Customer A", "date": "December 2026", "datasets": [full]})
expect("content kind: the builder accepts an open-world dataset with no Languages row", code == 0 and "Languages" not in page, log)
code, log, page = build({"customer": "Customer A", "date": "December 2026", "datasets": [dict(full, content_kind="scripted")]})
expect("content kind: the builder stops on a scripted dataset with no Languages row", code != 0 and "'Languages' is missing" in log, log)
code, log, page = build({"customer": "Customer A", "date": "December 2026", "datasets": [dict(full, content_kind="sports")]})
expect("content kind: the builder stops on a content kind that is not known", code != 0 and "content_kind must be one of" in log, log)
open_entry = dict(ENTRY, text=open_entry["text"].replace("| Camera movement | Static positions. Some cameras pan and zoom. |\n", ""))
code, log, got = catalog(open_entry)
expect("content kind: an open-world entry must have the other standard rows", code == 0 and any("Camera movement" in w for w in got["warnings"]), log)
code, log, got = catalog(entry_with('"Status":"Approved"', '"Status":"Approved","Content kind":"sports"'))
expect("content kind: stops on a content kind that is not known", code == 1 and "Content kind" in log, log)
# the starting section of a dataset that is not in the catalog
NEW = [sys.executable, str(SKILL / "scripts/new_dataset.py")]


def new_dataset(*more):
    out = TMP / "new.json"
    out.unlink(missing_ok=True)
    r = subprocess.run(NEW + ["--out", str(out), *more], capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr, json.loads(out.read_text()) if out.exists() else None


for kind in ("video", "multicam-video", "other"):
    code, log, got = new_dataset("--name", "New dataset", "--data-type", kind)
    code2, log2, page = build({"customer": "Customer A", "date": "December 2026", "datasets": [got]}) if got else (1, log, "")
    expect(f"new dataset: the starting section of type '{kind}' builds", code == 0 and code2 == 0 and "<h2>New dataset</h2>" in page
           and "To be confirmed" in page, log + log2)
code, log, got = new_dataset("--name", "New gripper data", "--data-type", "handheld-gripper", "--variants", "Device 1, Device 2")
specs = got["blocks"][1] if got else {}
code2, log2, page = build({"customer": "Customer A", "date": "December 2026", "datasets": [got]}) if got else (1, log, "")
expect("new dataset: one column for each variant", code == 0 and code2 == 0 and specs.get("columns") == ["Spec", "Device 1", "Device 2"]
       and specs["rows"][0] == ["Cameras per episode", "To be confirmed", "To be confirmed"] and specs["rows"][-1] == ["Samples", "Available upon request"], log + log2)
code, log, got = new_dataset("--name", "New data", "--data-type", "other")
expect("new dataset: says when the type has no standard rows", "no standard rows" in log and [r[0] for r in got["blocks"][1]["rows"]][:2] == ["Format", "Resolution or size"], log)
code, log, got = new_dataset("--name", "New data", "--data-type", "audio")
expect("new dataset: stops on a data type that is not known", code != 0 and got is None, log)
# a table that Docs made has no borders in its style: Docs draws them, and the format step removes them
plain_table = doc_json(brand["dataset_heading_color"], brand["table_header_fill"], brand["font"], 0)
for row_ in plain_table["content"]["tabs"][0]["documentTab"]["body"]["content"][2]["table"]["tableRows"]:
    for cell_ in row_["tableCells"]:
        for side in ("borderLeft", "borderRight", "borderTop"):
            cell_["tableCellStyle"].pop(side, None)
code, log, fixes = fix(plain_table)
expect("format: removes the borders that Docs draws on a new table", code == 2 and "borders at the sides or the top" in log, log)
# the requests that add a dataset section at the end of a doc that exists
ADD = [sys.executable, str(SKILL / "scripts/add_dataset.py")]


def add_dataset(doc, dataset):
    src, data, out = TMP / "doc_add.json", TMP / "dataset_add.json", TMP / "add.json"
    src.write_text(json.dumps(doc))
    data.write_text(json.dumps(dataset))
    out.unlink(missing_ok=True)
    r = subprocess.run(ADD + [str(src), str(data), "--out", str(out)], capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr, json.loads(out.read_text()) if out.exists() else None


base_doc = doc_json(brand["dataset_heading_color"], brand["table_header_fill"], brand["font"], 0)
end = base_doc["content"]["tabs"][0]["documentTab"]["body"]["content"][-1]["endIndex"]
code, log, starter = new_dataset("--name", "Second dataset", "--data-type", "handheld-gripper", "--variants", "Device 1,Device 2")
code, log, got = add_dataset(base_doc, starter)
reqs = got["requests"] if got else []
kinds = [next(iter(r)) for r in reqs]
first = reqs[0]["insertText"] if reqs else {}
expect("add dataset: starts after the last paragraph, with the next number", code == 0 and got["revisionId"] == "rev-1"
       and first.get("location") == {"index": end - 1} and first.get("text") == "\n2. Second dataset", log)
expect("add dataset: adds tables, then styles, then bullets last", kinds.count("insertTable") == 2 and kinds[-1] == "createParagraphBullets"
       and max(i for i, k in enumerate(kinds) if k in ("insertText", "insertTable")) < min(i for i, k in enumerate(kinds) if k not in ("insertText", "insertTable")), str(kinds))
table_at = kinds.index("insertTable")
fills = [r["insertText"]["location"]["index"] for r in reqs[table_at + 1:table_at + 5]]
expect("add dataset: fills the last cell of a table first", fills == sorted(fills, reverse=True) and len(set(fills)) == 4, str(fills))
headings = [r["updateParagraphStyle"]["paragraphStyle"]["namedStyleType"] for r in reqs if "updateParagraphStyle" in r]
expect("add dataset: one dataset heading and a heading for each block", headings.count("HEADING_2") == 1 and headings.count("HEADING_3") == 4, str(headings))
expect("add dataset: pins the header row of a table with a header", kinds.count("pinTableHeaderRows") == 2, str(kinds))
code, log, got = add_dataset(base_doc, dict(starter, name="Dataset"))
expect("add dataset: stops when the doc has a dataset with the same name", code != 0 and got is None and "has a dataset with this name" in log, log)
# a new dataset gets a row in the summary table, before the new section
def summary_doc():
    doc = doc_json(brand["dataset_heading_color"], brand["table_header_fill"], brand["font"], 0)
    body = doc["content"]["tabs"][0]["documentTab"]["body"]["content"]
    cell_ = lambda text, start: {"startIndex": start - 1, "endIndex": start + len(text), "content": [
        {"startIndex": start, "endIndex": start + len(text), "paragraph": {"elements": [{"startIndex": start, "endIndex": start + len(text), "textRun": {"content": text, "textStyle": {}}}],
                                                                             "paragraphStyle": {"namedStyleType": "NORMAL_TEXT"}}}], "tableCellStyle": {}}
    summary = {"startIndex": 200, "endIndex": 240, "table": {"rows": 2, "columns": 2, "tableStyle": {"tableColumnProperties": [{}, {}]}, "tableRows": [
        {"startIndex": 201, "endIndex": 220, "tableCells": [cell_("DATASET\n", 203), cell_("VOLUME\n", 212)]},
        {"startIndex": 220, "endIndex": 239, "tableCells": [cell_("1. Dataset\n", 222), cell_("~10 hours\n", 230)]}]}}
    body.insert(0, summary)
    return doc


code, log, got = add_dataset(summary_doc(), starter)
reqs = got["requests"] if got else []
kinds = [next(iter(r)) for r in reqs]
moved = 1 + 2 * 2 + len("2. Second dataset") + len("To be confirmed")
expect("add dataset: adds a row to the summary table first", code == 0 and kinds[0] == "insertTableRow"
       and reqs[0]["insertTableRow"]["tableCellLocation"] == {"tableStartLocation": {"index": 200}, "rowIndex": 1, "columnIndex": 0}
       and reqs[2]["insertText"] == {"location": {"index": 241}, "text": "2. Second dataset"} and reqs[1]["insertText"]["text"] == "To be confirmed", str(reqs[:3]))
expect("add dataset: the new section starts after the content that the new row moved",
       reqs[3]["insertText"]["location"]["index"] == end - 1 + moved and reqs[3]["insertText"]["text"] == "\n2. Second dataset", str(reqs[3]))
# the requests that update a dataset section of a doc from a dataset file
UPDATE = [sys.executable, str(SKILL / "scripts/update_dataset.py")]


def update_dataset(doc, dataset):
    src, data, out = TMP / "doc_upd.json", TMP / "dataset_upd.json", TMP / "upd.json"
    src.write_text(json.dumps(doc))
    data.write_text(json.dumps(dataset))
    out.unlink(missing_ok=True)
    r = subprocess.run(UPDATE + [str(src), str(data), "--out", str(out)], capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr, json.loads(out.read_text()) if out.exists() else None


section = {"name": "Dataset", "description": "Text.", "blocks": [
    {"type": "table", "title": "Available Hours", "columns": ["Spec", "One", "Two"], "rows": [["Rate", "25", "60"], ["Size", "1", "2"]]}]}
code, log, got = update_dataset(base_doc, section)
reqs = got["requests"] if got else []
kinds = [next(iter(r)) for r in reqs]
expect("update dataset: replaces a cell that differs and keeps a cell that is the same", code == 0 and "'30' -> '25'" in log and "'60'" not in log
       and {"insertText": {"location": {"index": 67}, "text": "25"}} in reqs, log)
expect("update dataset: adds a row that is in the file and not in the doc", "new row 'Size'" in log and kinds.count("insertTableRow") == 1, log)
starts = [r["insertText"]["location"]["index"] for r in reqs if "insertText" in r and r["insertText"]["text"] in ("25", "Size")]
expect("update dataset: the last change in the doc is first", starts == sorted(starts, reverse=True) and kinds[0] == "insertTableRow", str(kinds))
same = {"name": "Dataset", "description": "Text.", "blocks": [
    {"type": "table", "title": "Available Hours", "columns": ["Spec", "One", "Two"], "rows": [["Rate", "30", "60"]]}]}
code, log, got = update_dataset(base_doc, same)
expect("update dataset: no change to a row that is the same", code == 0 and "row 'Rate'" not in log and "new row" not in log, log)
code, log, got = update_dataset(base_doc, dict(section, name="Other dataset"))
expect("update dataset: stops when the doc has no dataset with the name", code != 0 and got is None and "no dataset with this name" in log, log)

# the differences between a doc and the catalog, and the catalog edits for the lines that the user approved
SYNC = [sys.executable, str(SKILL / "scripts/sync_catalog.py")]
SYNC_DOC = """# **Aven Labs Dataset Specs**
Prepared for Customer A, December 2026
|  |  |  |
| :- | :- | :- |
| **DATASET** | **AVAILABLE VOLUME** | **PRICE** |
| 1\\. Multicam studio video | \\~1,100 camera-hours | To be confirmed |

## **1. Multicam studio video**
<comment_start id=doco.a1>Studio programs from two broadcasters. Each program has 3 to 5 synchronized camera feeds and the directed program feed. The collection suits multi-view video understanding and cross-camera event analysis.<comment_end id=doco.a1>
### **Available Hours**
|  |  |
| :- | :- |
| **SOURCE** | **HOURS** |
| Partner 1 | \\~700 |

### **Technical Specs**
|  |  |
| :- | :- |
| Cameras per scene | 3 to 5 |
| Camera movement | Static positions. Some cameras pan and zoom. |
| Synchronization | Shared timecode. The feeds are aligned to the frame. |
| Program feed | Included, with channel logo and lower thirds |
| Format | 1080p HEVC (H.265) MP4 |
| Source files | Transcodes of each feed. Original files on request. |
| Aspect ratio | 16:9 landscape |
| Frame rate | 25 fps, constant |
| Interlacing | No. Progressive on all files. |
| Bit depth and color | 8-bit SDR |
| Audio | AAC, 48 kHz, stereo. Some camera feeds are picture-only; audio is on the program feed. |
| Languages | To be confirmed |
| Dubbing | No |
| Burned-in subtitles and graphics | Camera feeds: none. Program feed: channel logo and lower thirds. |
| File length | To be confirmed |
| Samples | Available upon request |

### **Available Metadata**
With each file, we provide:
  - Program, episode and recording date
  - Camera ID, duration, resolution, frame rate, codec and bitrate
  - File size and SHA-256 checksum
  - On request:
  - Face blurring
  - Conversion to a preferred delivery format
"""


def sync(doc, *more, entry=None):
    """Run `compare` on a doc text and the entry of the fixture. Return (exit code, output, plan or None)."""
    src, ent, out = TMP / "sync_doc.md", TMP / "sync_entry.txt", TMP / "plan.json"
    src.write_text(json.dumps({"title": "[Customer A] Aven Labs Dataset Specs - December 2026", "fileContent": doc}))
    ent.write_text(json.dumps(entry or ENTRY))
    out.unlink(missing_ok=True)
    r = subprocess.run(SYNC + ["compare", str(src), str(ent), "--out", str(out), *more], capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr, json.loads(out.read_text()) if out.exists() else None


def sync_apply(*words):
    """Run `apply` on the plan of the last `sync`. Return (exit code, output, edits of the first entry or None)."""
    out = TMP / "edits.json"
    out.unlink(missing_ok=True)
    r = subprocess.run(SYNC + ["apply", str(TMP / "plan.json"), "--today", "2026-12-11", "--out", str(out), *words], capture_output=True, text=True)
    got = json.loads(out.read_text())["entries"] if out.exists() else None
    return r.returncode, r.stdout + r.stderr, got[0] if got else got


def line_of(plan, field):
    return next((line for line in plan["lines"] if line["field"] == field), {})


code, log, plan = sync(SYNC_DOC)
expect("sync: a doc that is the same as the entry has no line to apply", code == 0 and [line["group"] for line in plan["lines"]] == ["SKIP"]
       and "Available Hours" in plan["lines"][0]["new"], log)
changed = (SYNC_DOC.replace("the directed program feed. The collection", "the directed programme feed. The collection")
           .replace("| Languages | To be confirmed |", "| Languages | English |")
           .replace("| Frame rate | 25 fps, constant |", "| Frame rate | 50 fps, constant |")
           .replace("| Dubbing | No |", "| Dubbing | To be confirmed |")
           .replace("| Samples | Available upon request |", "| Lens | Wide \\| normal |\n| Samples | [Viewer](https://samples.example.com/a/) |")
           .replace("  - Face blurring\n", "").replace("  - On request:", "  - Weather\n  - On request:")
           .replace("\\~1,100 camera-hours | To be confirmed", "\\~400 camera-hours | $95 / camera-hour"))
code, log, plan = sync(changed)
group = lambda field: line_of(plan, field).get("group")
expect("sync: a changed word, a first value, a new row and a new item are in the group UPDATE", code == 0 and group("Description") == "UPDATE"
       and group("Technical Specs / Languages") == "UPDATE" and group("Technical Specs / Lens") == "UPDATE"
       and [line["new"] for line in plan["lines"] if line["reason"] == "new item"] == ["Weather"], log)
expect("sync: the list shows the part of a long text that is different", "programme" in log, log)
expect("sync: a number, a volume and an item that is not in the doc are in the group DECIDE", group("Technical Specs / Frame rate") == "DECIDE"
       and group("Current volume") == "DECIDE" and any(line["old"] == "Face blurring" and line["group"] == "DECIDE" for line in plan["lines"]), log)
expect("sync: 'To be confirmed' in the doc never replaces a value of the catalog", group("Technical Specs / Dubbing") == "SKIP", log)
expect("sync: a sample link and a price are never written to the catalog", group("Samples") == "SKIP" and "Price" in line_of(plan, "Not in the catalog").get("new", ""), log)
expect("sync: compare never reads the internal notes into a line", "Northwind" not in json.dumps(plan["lines"]), "")
code, log, edit = sync_apply("--approve", "update")
updates = edit["content_updates"] if edit else []
expect("sync: 'update' applies only the group UPDATE", code == 0 and edit["lines"] == [line["id"] for line in plan["lines"] if line["group"] == "UPDATE"]
       and not any("50 fps" in u["new_str"] or "Face blurring" in u["old_str"] for u in updates) and "Current volume" not in edit["properties"], log)
expect("sync: a new row goes below the last row, with the pipe escaped", {"old_str": "| File length | To be confirmed |",
       "new_str": "| File length | To be confirmed |\n| Lens | Wide \\| normal |"} in updates, json.dumps(updates))
expect("sync: a new item goes after the item before it", {"old_str": "- File size and SHA-256 checksum", "new_str": "- File size and SHA-256 checksum\n- Weather"} in updates, json.dumps(updates))
expect("sync: apply sets the date Last reviewed and no status", edit["properties"] == {"date:Last reviewed:start": "2026-12-11", "date:Last reviewed:is_datetime": 0}, str(edit["properties"]))
text = ENTRY["text"]
expect("sync: each old text is in the entry one time only", all(text.count(u["old_str"]) == 1 for u in updates), json.dumps(updates))
numbers = [str(line["id"]) for line in plan["lines"] if line["group"] == "DECIDE"]
code, log, edit = sync_apply("--approve", "update", *numbers, "--volume-as-of", "2026-12-01")
updates = edit["content_updates"] if edit else []
expect("sync: a named line of the group DECIDE is applied", code == 0 and any("50 fps" in u["new_str"] for u in updates)
       and {"old_str": "- On request:\n  - Face blurring", "new_str": "- On request:"} in updates, json.dumps(updates))
expect("sync: an approved volume comes with its date", edit["properties"].get("Current volume") == "~400 camera-hours"
       and edit["properties"].get("date:Volume as of:start") == "2026-12-01", str(edit["properties"]))
code, log, edit = sync_apply("--approve", *numbers)
expect("sync: a volume with no date gives a warning", code == 0 and "WARNING" in log and "date:Volume as of:start" not in edit["properties"], log)
code, log, edit = sync_apply("--approve", "update", "--skip", str(line_of(plan, "Description")["id"]))
expect("sync: a skipped line is not applied", code == 0 and not any("programme" in u["new_str"] for u in edit["content_updates"]), log)
code, log, edit = sync_apply("--approve", str(line_of(plan, "Samples")["id"]))
expect("sync: stops when a line of the group SKIP is approved", code == 1 and edit is None and "SKIP" in log, log)
code, log, plan = sync(SYNC_DOC.replace("1. Multicam studio video**", "1. Studio video**").replace("1\\. Multicam studio video", "1\\. Studio video"))
expect("sync: says when an entry has no section in the doc", code == 0 and not plan["lines"] and "no section in the doc" in log and "Studio video" in log, log)
code, log, plan = sync(SYNC_DOC.replace("1. Multicam studio video**", "1. Studio video**").replace("1\\. Multicam studio video", "1\\. Studio video"),
                       "--match", "Studio video=Multicam studio video")
expect("sync: --match pairs a section with an entry, and the new name needs a decision", code == 0 and line_of(plan, "Dataset name").get("group") == "DECIDE"
       and line_of(plan, "Dataset name")["properties"] == {"Dataset": "Studio video"}, log)

# the sync compares a breakdown table
DOC_BREAKDOWN = ("### **Breakdown by Setting**\n|  |  |\n| :- | :- |\n| **SETTING** | **SHARE OF HOURS** |\n| Industrial | 55% |\n| Residential | 40% |\n"
                 "| Office | 5% |\n\nThe shares are by hours, for all the data.\n### **Available Metadata**")
code, log, plan = sync(SYNC_DOC.replace("### **Available Metadata**", DOC_BREAKDOWN), entry=with_breakdown)
fields = {line["field"]: line for line in plan["lines"]}
expect("breakdown: the sync compares the rows of a breakdown table", code == 0
       and fields.get("Breakdown by Setting / Industrial", {}).get("group") == "DECIDE" and fields.get("Breakdown by Setting / Office", {}).get("group") == "UPDATE"
       and "Breakdown by Setting / Residential" not in fields and "Breakdown by Setting / SETTING" not in fields
       and "Breakdown by Setting" not in fields.get("Not in the catalog", {}).get("new", ""), log)
code, log, plan = sync(SYNC_DOC.replace("### **Available Metadata**", DOC_BREAKDOWN))
expect("breakdown: the sync says when the entry has no section for a breakdown table of the doc", code == 0
       and any(line["field"] == "Breakdown by Setting" and line["group"] == "SKIP" for line in plan["lines"]), log)

print(f"\n{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
