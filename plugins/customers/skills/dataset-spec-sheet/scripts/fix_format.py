"""Find formatting in a Google Doc that differs from the brand, and write the Docs requests that correct it.

    python3 fix_format.py doc.json --out fixes.json [--brand brand.json]

`doc.json` is the result of the Docs `read_doc` tool, saved to a file. The script prints each difference
and writes `fixes.json`: {"revisionId": ..., "requests": [...]}. Send the requests with `update_doc` and
`writeControl.requiredRevisionId` set to that revision. The requests change fonts, sizes, weights, colors,
link colors, the highlight of each "To be confirmed", table fills, table lines, heading spacing, the left, right and bottom page margins, the
width of each table, and the setting that keeps a table row on one page. They never change text.
A table that a person adjusted keeps the proportions of its columns. A table with columns of equal
width gets the width of the label column and of the summary columns from `brand.json`.

Run the script on each new doc. The Drive converter does not set all of the format. Run it again on a
new read until it writes 0 requests.

The script does not add a page header and does not change text or the logo. It says when the page
header is missing or has another date than the doc.
Exit code 0 when the format is correct, 2 when there are differences. Standard library only.
"""
import argparse
import json
import re
import sys
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent
SPECS_TITLE = "Technical Specs"
OPEN_RE = re.compile(r"to be confirmed", re.IGNORECASE)
H3_SPACE = (14, 4)  # points above and below a block heading


def rgb(hex_color):
    return {k: round(int(hex_color[i:i + 2], 16) / 255, 3) for k, i in (("red", 1), ("green", 3), ("blue", 5))}


def same_color(found, want):
    found = found or {}
    return all(abs(found.get(k, 0) - want[k]) < 0.02 for k in want)


def color_of(style, key="foregroundColor"):
    return (style.get(key) or {}).get("color", {}).get("rgbColor")


class Doc:
    def __init__(self, raw, brand):
        content = raw.get("content", raw)
        tab = content["tabs"][0]["documentTab"] if content.get("tabs") else content
        self.revision = content.get("revisionId")
        self.body = tab["body"]["content"]
        self.page = tab.get("documentStyle") or {}
        self.tab_id = (content["tabs"][0].get("tabProperties") or {}).get("tabId") if content.get("tabs") else None
        self.headers = tab.get("headers") or {}
        self.named = {s["namedStyleType"]: s.get("textStyle", {}) for s in tab.get("namedStyles", {}).get("styles", [])}
        self.b = brand
        self.requests, self.notes, self.clean_run, self.last_heading = [], [], False, ""
        self.highlights = []
        self.seen_dataset = False
        h1, h2, h3 = brand["heading_sizes_pt"]
        w1, w2, w3 = brand["heading_weights"]
        # weight 700 is bold text. A lighter heading is not bold and has its weight in the font.
        weight = lambda w: {"bold": True} if w >= 700 else {"bold": False, "weight": w}
        body = {"font": brand["font"], "size": brand["body_size_pt"], "color": rgb(brand["text_color"])}
        self.targets = {
            "HEADING_1": {"font": brand["heading_font"], "size": h1, "color": rgb(brand["heading_color"]), **weight(w1)},
            "HEADING_2": {"font": brand["heading_font"], "size": h2, "color": rgb(brand["dataset_heading_color"]), **weight(w2)},
            "HEADING_3": {"font": brand["heading_font"], "size": h3, "color": rgb(brand["subheading_color"]), **weight(w3)},
            "NORMAL_TEXT": body,
        }
        self.muted = rgb(brand["muted_color"])

    def note(self, kind, where):
        self.notes.append((kind, where))

    # ---- text ----
    def paragraph(self, el, in_header_row=False, label_cell=False):
        """Compare one paragraph with its target. Add requests for the runs that differ."""
        para = el["paragraph"]
        kind = para.get("paragraphStyle", {}).get("namedStyleType", "NORMAL_TEXT")
        target = self.targets.get(kind)
        if not target:
            return
        if in_header_row:
            target = dict(target, color=rgb(self.b["table_header_text"]), size=self.b["table_header_size_pt"], bold=True)
        elif label_cell:
            target = dict(target, color=rgb(self.b["facts_label_text"]), bold=False, weight=500)
        text = "".join(r.get("textRun", {}).get("content", "") for r in para["elements"]).strip()
        if not text:
            return
        for run in para["elements"]:
            tr = run.get("textRun")
            if not tr or not tr["content"].strip():
                continue
            style = {**self.named.get(kind, {}), **tr.get("textStyle", {})}
            start, end = run["startIndex"], run["endIndex"]
            want, fields = {}, []
            font = (style.get("weightedFontFamily") or {}).get("fontFamily", "Arial")
            muted = kind == "NORMAL_TEXT" and not (in_header_row or label_cell) and same_color(color_of(style), self.muted)  # the "Prepared for" line and table notes
            if font != target["font"]:
                want["weightedFontFamily"] = {"fontFamily": target["font"], "weight": (style.get("weightedFontFamily") or {}).get("weight", 400)}
                fields.append("weightedFontFamily")
            size = (style.get("fontSize") or {}).get("magnitude", 11)
            if abs(size - target["size"]) > 0.3 and not muted:
                want["fontSize"] = {"magnitude": target["size"], "unit": "PT"}
                fields.append("fontSize")
            color = rgb(self.b["link_color"]) if style.get("link") else target["color"]  # a link has its own color and an underline
            if not muted and not same_color(color_of(style), color):
                want["foregroundColor"] = {"color": {"rgbColor": color}}
                fields.append("foregroundColor")
            if style.get("link") and not style.get("underline"):
                want["underline"] = True
                fields.append("underline")
            if "bold" in target and bool(style.get("bold")) != target["bold"]:
                want["bold"] = target["bold"]
                fields.append("bold")
            weight = target.get("weight")
            found_weight = (style.get("weightedFontFamily") or {}).get("weight", 400)
            if kind == "NORMAL_TEXT" and not weight and not in_header_row and found_weight not in (400, 700):
                weight = 400  # body text is regular. A person can make text bold, which is weight 700.
            if weight and "weightedFontFamily" not in want and (style.get("weightedFontFamily") or {}).get("weight") != weight:
                fields.append("weightedFontFamily")
            if weight and "weightedFontFamily" in fields:
                want["weightedFontFamily"] = {"fontFamily": target["font"], "weight": weight}
            # Docs removes bold when a request sets the font with weight 400, so a bold run sets bold again
            if "weightedFontFamily" in fields and "bold" not in fields and target.get("bold", style.get("bold")):
                want["bold"] = True
                fields.append("bold")
            if not fields:
                self.clean_run = True  # a correct run is between the last request and the next one
            if fields:
                self.add_text(start, end, want, ",".join(fields))
                self.note(f"{kind.replace('_', ' ').lower()} text: {', '.join(fields)}", text[:40])
        if kind == "NORMAL_TEXT" and not in_header_row:
            self.open_values(para)
        if kind == "HEADING_3":
            ps = para.get("paragraphStyle", {})
            above, below = (ps.get("spaceAbove") or {}).get("magnitude"), (ps.get("spaceBelow") or {}).get("magnitude")
            if (above, below) != H3_SPACE:
                self.requests.append({"updateParagraphStyle": {
                    "range": {"startIndex": el["startIndex"], "endIndex": el["endIndex"]},
                    "paragraphStyle": {"spaceAbove": {"magnitude": H3_SPACE[0], "unit": "PT"}, "spaceBelow": {"magnitude": H3_SPACE[1], "unit": "PT"}},
                    "fields": "spaceAbove,spaceBelow"}})
                self.note("block heading: space above and below", text[:40])

    def open_values(self, para):
        """Give each "To be confirmed" the highlight. Remove the highlight from text that is not an open value."""
        runs = [r for r in para["elements"] if r.get("textRun")]
        text = "".join(r["textRun"]["content"] for r in runs)
        index = lambda pos: runs[0]["startIndex"] + len(text[:pos].encode("utf-16-le")) // 2
        shade = rgb(self.b["open_value_highlight"])

        def change(start, end, style):
            last = self.highlights[-1]["updateTextStyle"] if self.highlights else None
            # open values in cells that are side by side have 1 to 3 positions between them (the cell and row marks)
            if last and style and last["textStyle"] == style and 0 <= index(start) - last["range"]["endIndex"] <= 3:
                last["range"]["endIndex"] = index(end)
            else:
                self.highlights.append({"updateTextStyle": {"range": {"startIndex": index(start), "endIndex": index(end)},
                                                            "textStyle": style, "fields": "backgroundColor"}})

        lit, pos = [], 0  # for each character: does it have the highlight
        for r in runs:
            on = same_color(color_of(r["textRun"].get("textStyle", {}), "backgroundColor"), shade)
            lit += [on] * len(r["textRun"]["content"])
        for found in OPEN_RE.finditer(text):
            if not all(lit[found.start():found.end()]):
                change(found.start(), found.end(), {"backgroundColor": {"color": {"rgbColor": shade}}})
                self.note("open value: highlight", text.strip()[:40])
            if any(lit[pos:found.start()]) and text[pos:found.start()].strip():
                change(pos, found.start(), {})
                self.note("highlight on text that is not an open value: removed", text.strip()[:40])
            pos = found.end()
        if any(lit[pos:]) and text[pos:].strip():
            change(pos, len(text.rstrip("\n")), {})
            self.note("highlight on text that is not an open value: removed", text.strip()[:40])

    def add_text(self, start, end, style, fields):
        """Add a text style request. Join it with the request before it when the two touch and are the same."""
        last = self.requests[-1].get("updateTextStyle") if self.requests else None
        # runs in cells that are side by side have 1 to 3 positions between them (the cell and row marks)
        near = last and 0 <= start - last["range"]["endIndex"] <= 3 and not self.clean_run
        self.clean_run = False
        if near and last["fields"] == fields and last["textStyle"] == style:
            last["range"]["endIndex"] = end
        else:
            self.requests.append({"updateTextStyle": {"range": {"startIndex": start, "endIndex": end}, "textStyle": style, "fields": fields}})

    # ---- tables ----
    def table(self, el):
        t, start = el["table"], el["startIndex"]
        rows = t["tableRows"]
        first = rows[0]
        runs = [r["textRun"] for c in first["tableCells"] for p in c["content"] if "paragraph" in p
                for r in p["paragraph"]["elements"] if r.get("textRun", {}).get("content", "").strip()]
        has_header = bool(first.get("tableRowStyle", {}).get("tableHeader")) or (
            t["columns"] > 2 and runs and all(r.get("textStyle", {}).get("bold") for r in runs))
        facts = not has_header and t["columns"] == 2
        # a Technical Specs table with a header row has the same label column as a facts table
        specs = has_header and self.last_heading == SPECS_TITLE.lower()
        where = (runs[0]["content"].strip() if runs else "table")[:30]

        def cell_range(row, col, row_span, col_span):
            return {"tableCellLocation": {"tableStartLocation": {"index": start}, "rowIndex": row, "columnIndex": col},
                    "rowSpan": row_span, "columnSpan": col_span}

        def fill(cells, hex_color, area, label):
            want = rgb(hex_color)
            found = [color_of(c.get("tableCellStyle", {}), "backgroundColor") for c in cells]
            # a cell with no fill is the same as a white cell
            if any(not same_color(f, want) and not (f is None and hex_color.lower() == "#ffffff") for f in found):
                self.requests.append({"updateTableCellStyle": {"tableRange": area, "tableCellStyle": {"backgroundColor": {"color": {"rgbColor": want}}},
                                                               "fields": "backgroundColor"}})
                self.note(label, where)

        if has_header:
            fill(first["tableCells"], self.b["table_header_fill"], cell_range(0, 0, 1, t["columns"]), "table header row: fill")
        if facts:
            fill([r["tableCells"][0] for r in rows], self.b["facts_label_fill"], cell_range(0, 0, t["rows"], 1), "label column: fill")
        if specs and len(rows) > 1:
            fill([r["tableCells"][0] for r in rows[1:]], self.b["facts_label_fill"], cell_range(1, 0, t["rows"] - 1, 1), "label column: fill")

        # a row stays on one page: it does not split between two pages
        if any(not r.get("tableRowStyle", {}).get("preventOverflow") for r in rows):
            self.requests.append({"updateTableRowStyle": {"tableStartLocation": {"index": start}, "tableRowStyle": {"preventOverflow": True},
                                                          "fields": "preventOverflow"}})
            self.note("table: a row can split between two pages", where)

        prefer = None
        if facts or specs:  # the label column has a set width; the other columns share the rest
            label = self.b["facts_label_width_pct"]
            prefer = [label] + [(100 - label) / (t["columns"] - 1)] * (t["columns"] - 1)
        elif has_header and not self.seen_dataset:  # the summary table is before the first dataset heading
            prefer = self.b.get("summary_column_widths_pct")
        self.table_width(t, start, where, prefer)

        line = {"width": {"magnitude": 0.75, "unit": "PT"}, "dashStyle": "SOLID", "color": {"color": {"rgbColor": rgb(self.b["table_border_color"])}}}
        none = {"width": {"magnitude": 0, "unit": "PT"}, "dashStyle": "SOLID", "color": {"color": {"rgbColor": rgb("#ffffff")}}}
        cells = [c for r in rows for c in r["tableCells"]]
        def width(c, side):
            """Width of one border of a cell. A cell with no border in its style has the border that Docs draws: 1 pt, black."""
            border = c.get("tableCellStyle", {}).get(side)
            return 1 if border is None else (border.get("width", {}).get("magnitude", 0) or 0)
        # Docs keeps the line between two rows as the top border of the lower row, so only the first row can have a wrong top border
        # the lines between the cells of the header row are not side borders: see the divider below
        plain = [r["tableCells"] for r in (rows[1:] if has_header else rows)]
        edges = [(first["tableCells"][0], "borderLeft"), (first["tableCells"][-1], "borderRight")] if has_header else []
        sides = (any(width(c, side) > 0 for r in plain for c in r for side in ("borderLeft", "borderRight")) or any(width(c, side) > 0 for c, side in edges)
                 or any(width(c, "borderTop") > 0 for c in first["tableCells"]))
        if sides:
            # Two requests. The line between two rows is the bottom border of one row and the top border of the next.
            # In one request, the top border with no width removes that line. The second request puts it back.
            self.requests.append({"updateTableCellStyle": {"tableStartLocation": {"index": start},
                                                           "tableCellStyle": {"borderLeft": none, "borderRight": none, "borderTop": none},
                                                           "fields": "borderLeft,borderRight,borderTop"}})
            self.requests.append({"updateTableCellStyle": {"tableStartLocation": {"index": start}, "tableCellStyle": {"borderBottom": line},
                                                           "fields": "borderBottom"}})
            self.note("table: borders at the sides or the top", where)
        # a thin light line below each row, and a dark line below the last row to close the table
        def wrong(c, want_width, want_color):
            border = c.get("tableCellStyle", {}).get("borderBottom") or {}
            return abs(width(c, "borderBottom") - want_width) > 0.01 or not same_color(color_of(border, "color"), rgb(want_color))
        between = any(wrong(c, 0.75, self.b["table_border_color"]) for r in rows[:-1] for c in r["tableCells"])
        if between and not sides:
            self.requests.append({"updateTableCellStyle": {"tableStartLocation": {"index": start}, "tableCellStyle": {"borderBottom": line}, "fields": "borderBottom"}})
            self.note("table: lines between the rows", where)
        if sides or between or any(wrong(c, 1, self.b["table_end_rule"]) for c in rows[-1]["tableCells"]):
            end = dict(line, width={"magnitude": 1, "unit": "PT"}, color={"color": {"rgbColor": rgb(self.b["table_end_rule"])}})
            self.requests.append({"updateTableCellStyle": {"tableRange": cell_range(len(rows) - 1, 0, 1, t["columns"]), "tableCellStyle": {"borderBottom": end},
                                                           "fields": "borderBottom"}})
            if not sides and not between:
                self.note("table: line below the last row", where)

        # thin light lines divide the columns in the dark header row
        inner = first["tableCells"][1:] if has_header else []
        if inner and (sides or any(width(c, "borderLeft") != 0.75 or not same_color(color_of(c.get("tableCellStyle", {}).get("borderLeft") or {}, "color"),
                                                                                    rgb(self.b["table_header_divider"])) for c in inner)):
            divider = dict(line, color={"color": {"rgbColor": rgb(self.b["table_header_divider"])}})
            self.requests.append({"updateTableCellStyle": {"tableRange": cell_range(0, 1, 1, t["columns"] - 1), "tableCellStyle": {"borderLeft": divider},
                                                           "fields": "borderLeft"}})
            if not sides:
                self.note("table header row: lines between the columns", where)

        for r, row in enumerate(rows):
            for c, cell in enumerate(row["tableCells"]):
                for p in cell["content"]:
                    if "paragraph" in p:
                        self.paragraph(p, in_header_row=has_header and r == 0, label_cell=c == 0 and (facts or (specs and r > 0)))

    def margins(self):
        """Set the left, right and bottom page margins. Return the width between them, or None when the doc gives no page size."""
        want = self.b["page_margin_pt"]
        page_width = ((self.page.get("pageSize") or {}).get("width") or {}).get("magnitude")
        if not page_width:
            return None
        wants = {"marginLeft": want, "marginRight": want, "marginBottom": self.b["page_margin_bottom_pt"]}
        wrong = {side: w for side, w in wants.items() if abs((self.page.get(side) or {}).get("magnitude", 0) - w) > 0.5}
        if wrong:
            request = {"documentStyle": {side: {"magnitude": w, "unit": "PT"} for side, w in wrong.items()}, "fields": ",".join(wrong)}
            if self.tab_id:
                request["tabId"] = self.tab_id
            self.requests.append({"updateDocumentStyle": request})
            first = next(iter(wrong))
            self.note("page: margins", f"{(self.page.get(first) or {}).get('magnitude', 0):g} pt")
        return page_width - 2 * want

    def table_width(self, t, start, where, prefer=None):
        """Make the table as wide as the text area.

        The columns keep their proportions. A table with columns of equal width has not been adjusted,
        so it gets the `prefer` widths (percent of the text width) when there is one for each column.
        """
        widths = [(c.get("width") or {}).get("magnitude") for c in t.get("tableStyle", {}).get("tableColumnProperties", [])]
        if not self.text_width or not widths:
            return
        if not any(widths):  # a table that Docs made has no widths: its columns are equal and it is as wide as the text area
            widths = [self.text_width / len(widths)] * len(widths)
        elif not all(widths):
            return
        if prefer and len(prefer) == len(widths) and len(widths) > 1 and max(widths) - min(widths) < 0.5:
            target = [self.text_width * p / sum(prefer) for p in prefer]
        else:
            target = [w * self.text_width / sum(widths) for w in widths]
        if all(abs(w - x) <= 1 for w, x in zip(widths, target)):
            return
        groups = {}
        for i, w in enumerate(target):
            groups.setdefault(round(w, 2), []).append(i)
        for width, columns in groups.items():
            self.requests.append({"updateTableColumnProperties": {
                "tableStartLocation": {"index": start}, "columnIndices": columns,
                "tableColumnProperties": {"width": {"magnitude": width, "unit": "PT"}, "widthType": "FIXED_WIDTH"}, "fields": "width,widthType"}})
        self.note("table: width", where)

    def header_date(self, header_text):
        """Say when the date in the page header is not the date of the "Prepared for" line."""
        for el in self.body:
            text = "".join(r.get("textRun", {}).get("content", "") for r in el.get("paragraph", {}).get("elements", [])).strip()
            if text.lower().startswith("prepared for") and "," in text:
                date = text.rsplit(",", 1)[1].strip()
                if header_text.strip() and date and date.upper() not in header_text.upper():
                    self.notes.append((f"NOT CORRECTED: the page header does not have the date of the doc ({date}). Correct the header text by hand", ""))
                return

    def run(self):
        self.text_width = self.margins()
        for el in self.body:
            if "paragraph" in el:
                self.paragraph(el)
                if el["paragraph"].get("paragraphStyle", {}).get("namedStyleType", "") == "HEADING_2":
                    self.seen_dataset = True
                if el["paragraph"].get("paragraphStyle", {}).get("namedStyleType", "").startswith("HEADING"):
                    self.last_heading = "".join(r.get("textRun", {}).get("content", "") for r in el["paragraph"]["elements"]).strip().lower()
            elif "table" in el:
                self.table(el)
        self.requests += self.highlights
        header_text = " ".join(r.get("textRun", {}).get("content", "") for h in self.headers.values() for e in h.get("content", [])
                               for p in ([e] if "paragraph" in e else [c2 for row in e.get("table", {}).get("tableRows", []) for c in row["tableCells"] for c2 in c["content"]])
                               for r in p.get("paragraph", {}).get("elements", []))
        self.header_date(header_text)
        pattern = r"\s+".join(re.escape(part).replace(re.escape("{date}"), r"\S.*") for part in self.b["header_text"].split())
        if not re.search(pattern, header_text):
            self.notes.append(("NOT CORRECTED: the page header does not have the confidential text with the date. Add it by hand, or with step 9 of SKILL.md if the doc has no header", ""))


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("doc", help="result of the Docs read_doc tool, saved to a file")
    ap.add_argument("--out", required=True, help="JSON file to write with the revision and the requests")
    ap.add_argument("--brand", default=str(SKILL / "brand.json"))
    ap.add_argument("--limit", type=int, default=100, help="most requests to write in one file (default 100). Read the doc again and run again for the rest.")
    args = ap.parse_args()
    doc = Doc(json.loads(Path(args.doc).read_text()), json.loads(Path(args.brand).read_text()))
    doc.run()
    counts = {}
    for kind, where in doc.notes:
        counts.setdefault(kind, []).append(where)
    for kind, places in counts.items():
        example = f" (for example: {places[0]})" if places[0] else ""
        print(f"{len(places):3} x {kind}{example}")
    batch = doc.requests[:args.limit]
    Path(args.out).write_text(json.dumps({"revisionId": doc.revision, "requests": batch}, indent=1))
    print(f"{len(batch)} of {len(doc.requests)} request(s) written to {args.out}. Revision: {doc.revision}")
    if len(batch) < len(doc.requests):
        print("Send these, read the doc again, and run the script again for the rest.")
    sys.exit(2 if doc.notes else 0)


if __name__ == "__main__":
    main()
