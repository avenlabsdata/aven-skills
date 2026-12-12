"""Build the HTML of a branded dataset spec sheet from a JSON content file.

    python3 build_doc.py content.json --out sheet.html [--brand brand.json] [--forbid names.txt] [--no-logo-check]

It writes two files: the HTML of the document body, and `<out>.header.json` with the Docs requests
for the page header (company, date and "CONFIDENTIAL" at the left, logo at the right).

The content file holds the facts. This script holds the layout and the brand. Upload the HTML with the
Drive connector (`contentMimeType: text/html`); Drive converts it to a Google Doc.

The script stops with exit code 1 when the content has an empty value, a placeholder, or a forbidden name.
Standard library only.
"""
import argparse
import html
import json
import re
import sys
import urllib.request
from pathlib import Path

import spec_rows

SKILL = Path(__file__).resolve().parent.parent
BLOCK_TYPES = ("table", "facts", "list", "text")
SPECS_TITLE = "Technical Specs"
NO_SAMPLES = "Available upon request"
METADATA_TITLE = "Available Metadata"
TIMING_TITLE = "Availability and Delivery Timing"
PLACEHOLDER_RE = re.compile(r"\b(TBD|TODO|XXX+|lorem ipsum|placeholder)\b|<[a-z_ ]+>|\?\?+", re.IGNORECASE)
LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)|(https?://[^\s<]+[^\s<.,;:)])")
BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
OPEN_RE = re.compile(r"(to be confirmed)(?![^<]*>)", re.IGNORECASE)


def inline(text):
    """Escape a text value. Convert [text](url), bare URLs and **bold** to HTML."""
    out, pos = [], 0
    text = str(text)
    for m in LINK_RE.finditer(text):
        out.append(html.escape(text[pos:m.start()]))
        label, url = (m.group(1), m.group(2)) if m.group(2) else (re.sub(r"^https?://", "", m.group(3)), m.group(3))
        out.append(f'<a href="{html.escape(url)}">{html.escape(label)}</a>')
        pos = m.end()
    out.append(html.escape(text[pos:]))
    # "To be confirmed" has a highlight, so that a person finds each open value before the doc goes out.
    return OPEN_RE.sub(r'<span class="o">\1</span>', BOLD_RE.sub(r"<b>\1</b>", "".join(out)))


def strings(node, path):
    """Yield (path, string) for every string in the content."""
    if isinstance(node, str):
        yield path, node
    elif isinstance(node, list):
        for i, item in enumerate(node):
            yield from strings(item, f"{path}[{i}]")
    elif isinstance(node, dict):
        for key, item in node.items():
            yield from strings(item, f"{path}.{key}" if path else key)


def validate(content, forbidden):
    """Return the list of problems in the content."""
    errors = []
    for key in ("customer", "date", "datasets"):
        if not content.get(key):
            errors.append(f"{key}: required")
    for path, value in strings(content, ""):
        if not value.strip():
            errors.append(f"{path}: empty value. Write 'To be confirmed' or remove the row.")
        elif PLACEHOLDER_RE.search(value):
            errors.append(f"{path}: placeholder text: {value[:60]!r}")
        for name in forbidden:
            if re.search(rf"(?<![A-Za-z0-9]){re.escape(name)}(?![A-Za-z0-9])", value, re.IGNORECASE):
                errors.append(f"{path}: forbidden name '{name}'")
    for d, dataset in enumerate(content.get("datasets") or []):
        where = f"datasets[{d}]"
        if not dataset.get("name") or not dataset.get("description"):
            errors.append(f"{where}: name and description are required")
        for b, block in enumerate(dataset.get("blocks") or []):
            errors += check_block(block, f"{where}.blocks[{b}]")
        errors += check_specs(dataset, where)
        titles = [(block.get("title") or "").strip().lower() for block in dataset.get("blocks") or []]
        if METADATA_TITLE.lower() not in titles:
            errors.append(f"{where}: a dataset needs an '{METADATA_TITLE}' block. List the fields, or write one item: 'To be confirmed'.")
        if not titles or titles[-1] != TIMING_TITLE.lower():
            errors.append(f"{where}: the last block of a dataset must be '{TIMING_TITLE}'. Write 'To be confirmed' when the timing is not known.")
    if content.get("summary"):
        errors += check_block(dict(content["summary"], type="table"), "summary")
    return errors


def check_specs(dataset, where):
    """Return the problems with the data type and the Technical Specs rows of one dataset."""
    templates = spec_rows.load()
    kinds = ", ".join(list(templates) + [spec_rows.OTHER])
    kind = dataset.get("data_type")
    if kind not in templates and kind != spec_rows.OTHER:
        return [f"{where}: data_type must be one of {kinds}"]
    specs = [b for b in dataset.get("blocks") or [] if (b.get("title") or "").strip().lower() == SPECS_TITLE.lower()]
    if len(specs) != 1:
        return [f"{where}: a dataset needs one '{SPECS_TITLE}' block"]
    if kind == spec_rows.OTHER:
        return []
    content_kind = dataset.get("content_kind")
    if content_kind is not None and content_kind not in spec_rows.CONTENT_KINDS:
        return [f"{where}: content_kind must be one of {', '.join(spec_rows.CONTENT_KINDS)}, or not set"]
    problems, _ = spec_rows.check(kind, [row[0] for row in specs[0].get("rows") or [] if row], templates, content_kind)
    return [f"{where}: '{SPECS_TITLE}' for data type '{kind}': {p}" for p in problems]


APPROX_WORD_RE = re.compile(r"\b(about|approximately|approx\.?|around|roughly)\s+(?=[$\d])", re.IGNORECASE)


def approx_words(rows, where):
    """Return the table cells that have a word such as 'About' before a number. Tables use '~'."""
    return [f"{where}.rows[{i}]: write '~' before a number that is not exact, not a word: {cell[:40]!r}"
            for i, row in enumerate(rows) for cell in row if isinstance(cell, str) and APPROX_WORD_RE.search(cell)]


def check_block(block, where):
    """Return the problems in one block."""
    kind = block.get("type")
    if kind not in BLOCK_TYPES:
        return [f"{where}: type must be one of {', '.join(BLOCK_TYPES)}"]
    if kind == "table":
        columns, rows = block.get("columns") or [], block.get("rows") or []
        if not columns or not rows:
            return [f"{where}: a table needs columns and rows"]
        # a row of two cells is a label and one value that spans the other columns
        bad = [f"{where}.rows[{i}]: {len(r)} cells, {len(columns)} columns" for i, r in enumerate(rows) if len(r) not in (len(columns), 2)]
        return bad + approx_words(rows, where) + samples_row(block, where)
    if kind == "facts":
        rows = block.get("rows") or []
        bad = [f"{where}.rows[{i}]: a facts row is [label, value]" for i, r in enumerate(rows) if len(r) != 2]
        return bad or approx_words(rows, where) or (samples_row(block, where) if rows else [f"{where}: a facts block needs rows"])
    if kind == "list" and not block.get("items"):
        return [f"{where}: a list needs items"]
    if kind == "text" and not block.get("paragraphs"):
        return [f"{where}: a text block needs paragraphs"]
    return []


def samples_row(block, where):
    """Return a problem when a Technical Specs block has no Samples row."""
    if (block.get("title") or "").strip().lower() != SPECS_TITLE.lower():
        return []
    labels = [str(r[0]).strip().lower() for r in block.get("rows") or [] if r]
    if "samples" in labels:
        return []
    return [f"{where}: a '{SPECS_TITLE}' block needs a 'Samples' row. Give a link, or write '{NO_SAMPLES}'."]


class Renderer:
    """Turn validated content into HTML. One style block carries the brand, so the HTML stays small."""

    def __init__(self, brand, logo):
        self.b = brand
        self.logo = logo

    def css(self):
        b = self.b
        text = f"font-family:'{b['font']}';font-size:{b['body_size_pt']}pt"
        line = f"1px solid {b['table_border_color']}"
        # horizontal rules only: no side borders
        cell = f"border:none;border-bottom:{line};padding:4pt 6pt;vertical-align:top;{text}"
        h1, h2, h3 = b["heading_sizes_pt"]
        # The Drive converter knows bold and normal only. fix_format.py sets a weight such as 500 in the doc.
        w1, w2, w3 = ("bold" if w >= 700 else "normal" for w in b["heading_weights"])
        head = f"font-family:'{b['heading_font']}';color:{b['heading_color']}"
        body = f"{text};color:{b['text_color']};line-height:1.35"
        # One rule per element. The Drive converter drops the font of a grouped selector such as "h1,h2,h3".
        return (f"p{{{body}}}li{{{body}}}"
                f"h1{{{head};font-size:{h1}pt;font-weight:{w1};margin-bottom:2pt}}"
                f"h2{{font-family:'{b['heading_font']}';color:{b['dataset_heading_color']};font-size:{h2}pt;font-weight:{w2};margin-top:22pt}}"
                f"h3{{font-family:'{b['heading_font']}';color:{b['subheading_color']};font-size:{h3}pt;font-weight:{w3};margin-top:14pt;margin-bottom:4pt}}"
                f"table{{border-collapse:collapse;width:100%}}"
                f"td{{{cell};color:{b['text_color']}}}"
                # header row: small capitals on a dark fill. The capitals come from table(), not from CSS.
                # The Drive converter ignores page margins and font weight 500. fix_format.py sets them in the doc.
                f"th{{{cell};text-align:left;font-weight:bold;"
                f"font-size:{b['table_header_size_pt']}pt;background-color:{b['table_header_fill']};color:{b['table_header_text']}}}"
                f"td.k{{width:{b['facts_label_width_pct']}%;color:{b['facts_label_text']};background-color:{b['facts_label_fill']}}}"
                f"a{{color:{b['link_color']};text-decoration:underline}}"
                f"span.o{{background-color:{b['open_value_highlight']}}}"
                f"p.m{{color:{b['muted_color']};margin-bottom:12pt}}"
                f"p.n{{color:{b['muted_color']};font-size:{b['body_size_pt'] - 1}pt;margin-top:6pt}}")

    def paragraphs(self, value, cls=""):
        tag = f'<p class="{cls}">' if cls else "<p>"
        return "".join(f"{tag}{inline(t)}</p>" for t in ([value] if isinstance(value, str) else value))

    def table(self, columns, rows, labels=False):
        """`labels` gives the first column the look of the label column of a facts table."""
        head = "".join(f"<th>{inline(str(c).upper())}</th>" for c in columns)
        body = "".join(self.row(row, len(columns), labels) for row in rows)
        return f"<table><tr>{head}</tr>{body}</table>"

    def row(self, row, width, labels=False):
        first = '<td class="k">' if labels else "<td>"
        if len(row) == 2 and width > 2:
            return f'<tr>{first}{inline(row[0])}</td><td colspan="{width - 1}">{inline(row[1])}</td></tr>'
        return f"<tr>{first}{inline(row[0])}</td>" + "".join(f"<td>{inline(c)}</td>" for c in row[1:]) + "</tr>"

    def facts(self, rows):
        body = "".join(f'<tr><td class="k">{inline(k)}</td><td>{inline(v)}</td></tr>' for k, v in rows)
        return f"<table>{body}</table>"

    def items(self, items):
        out = []
        for item in items:
            if isinstance(item, dict):
                out.append(f"<li>{inline(item['text'])}{self.items(item.get('items') or [])}</li>")
            else:
                out.append(f"<li>{inline(item)}</li>")
        return f"<ul>{''.join(out)}</ul>" if out else ""

    def block(self, block):
        out = [f"<h3>{inline(block['title'])}</h3>"] if block.get("title") else []
        if block.get("intro"):
            out.append(self.paragraphs(block["intro"]))
        kind = block["type"]
        if kind == "table":
            specs = (block.get("title") or "").strip().lower() == SPECS_TITLE.lower()
            out.append(self.table(block["columns"], block["rows"], labels=specs))
        elif kind == "facts":
            out.append(self.facts(block["rows"]))
        elif kind == "list":
            out.append(self.items(block["items"]))
        else:
            out.append(self.paragraphs(block["paragraphs"]))
        if block.get("note"):
            out.append(self.paragraphs(block["note"], "n"))
        return "".join(out)

    def document(self, content):
        b = self.b
        title = content.get("title") or b["default_title"].format(company=b["company"])
        out = [f"<html><head><style>{self.css()}</style></head><body>"]
        out.append(f"<h1>{inline(title)}</h1>")
        out.append(f'<p class="m">Prepared for {inline(content["customer"])}, {inline(content["date"])}</p>')
        if content.get("summary"):
            out.append(self.block(dict(content["summary"], type="table")))
        datasets = content["datasets"]
        for n, dataset in enumerate(datasets, 1):
            number = f"{n}. " if len(datasets) > 1 else ""
            out.append(f"<h2>{number}{inline(dataset['name'])}</h2>")
            out.append(self.paragraphs(dataset["description"]))
            out += [self.block(block) for block in dataset.get("blocks") or []]
        if b.get("footer"):
            out.append(f'<p class="m">{inline(b["footer"])}</p>')
        out.append("</body></html>")
        return "".join(out)


def header_requests(brand, logo, date):
    """Return the Docs requests that fill a new, empty page header: text at the left, logo at the right.

    The positions are fixed for a header that `createHeader` just made: the table starts at 1, the
    paragraph of the left cell is at 4 and the paragraph of the right cell is at 6. HEADER_ID is the
    id from the `createHeader` reply. The date of the content file goes in the text, in capitals.
    """
    seg, text = "HEADER_ID", brand["header_text"].replace("{date}", date.upper())
    n = len(text.encode("utf-16-le")) // 2
    rgb = lambda h: {k: round(int(h[i:i + 2], 16) / 255, 3) for k, i in (("red", 1), ("green", 3), ("blue", 5))}
    none = {"width": {"magnitude": 0, "unit": "PT"}, "dashStyle": "SOLID", "color": {"color": {"rgbColor": rgb("#ffffff")}}}
    zero = {"magnitude": 0, "unit": "PT"}
    tiny = {"textStyle": {"fontSize": {"magnitude": 1, "unit": "PT"}}, "fields": "fontSize"}
    image = int(bool(logo))
    out = [{"insertTable": {"rows": 1, "columns": 2, "location": {"segmentId": seg, "index": 0}}}]
    if logo:
        size = {"width": {"magnitude": brand["logo_width_px"] * 0.75, "unit": "PT"}, "height": {"magnitude": brand["logo_height_px"] * 0.75, "unit": "PT"}}
        out.append({"insertInlineImage": {"uri": logo, "objectSize": size, "location": {"segmentId": seg, "index": 6}}})
    out += [
        {"insertText": {"location": {"segmentId": seg, "index": 4}, "text": text}},
        {"updateTextStyle": {"range": {"segmentId": seg, "startIndex": 4, "endIndex": 4 + n},
                             "textStyle": {"fontSize": {"magnitude": brand["header_size_pt"], "unit": "PT"},
                                           "weightedFontFamily": {"fontFamily": brand["heading_font"], "weight": 500},
                                           "foregroundColor": {"color": {"rgbColor": rgb(brand["muted_color"])}}},
                             "fields": "fontSize,weightedFontFamily,foregroundColor"}},
        {"updateParagraphStyle": {"range": {"segmentId": seg, "startIndex": 6 + n, "endIndex": 7 + n + image},
                                  "paragraphStyle": {"alignment": "END"}, "fields": "alignment"}},
        {"updateTableCellStyle": {"tableStartLocation": {"segmentId": seg, "index": 1},
                                  "tableCellStyle": {"contentAlignment": "MIDDLE", "borderTop": none, "borderBottom": none, "borderLeft": none,
                                                     "borderRight": none, "paddingLeft": zero, "paddingRight": zero},
                                  "fields": "contentAlignment,borderTop,borderBottom,borderLeft,borderRight,paddingLeft,paddingRight"}},
        # the empty paragraphs before and after the table
        {"updateTextStyle": {"range": {"segmentId": seg, "startIndex": 0, "endIndex": 1}, **tiny}},
        {"updateTextStyle": {"range": {"segmentId": seg, "startIndex": 8 + n + image, "endIndex": 9 + n + image}, **tiny}},
        {"updateDocumentStyle": {"tabId": "t.0", "documentStyle": {"marginHeader": {"magnitude": brand["header_margin_pt"], "unit": "PT"}},
                                 "fields": "marginHeader"}},
    ]
    return out


def logo_ok(url):
    """Return True when the logo URL answers with an image."""
    try:
        request = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "spec-sheet-builder"})
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status == 200 and response.headers.get("Content-Type", "").startswith("image/")
    except Exception:
        return False


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("content", help="JSON content file (see references/content-format.md)")
    ap.add_argument("--out", required=True, help="HTML file to write")
    ap.add_argument("--header-out", help="JSON file to write with the Docs requests for the page header (default: <out>.header.json)")
    ap.add_argument("--brand", default=str(SKILL / "brand.json"), help="brand file (default: the one in the skill)")
    ap.add_argument("--forbid", help="file with one forbidden name per line, for example partner names")
    ap.add_argument("--no-logo-check", action="store_true", help="do not test that the logo URL is reachable")
    args = ap.parse_args()

    content = json.loads(Path(args.content).read_text())
    brand = json.loads(Path(args.brand).read_text())
    forbidden = []
    if args.forbid:
        forbidden = [line.strip() for line in Path(args.forbid).read_text().splitlines() if line.strip()]
    errors = validate(content, forbidden)
    if errors:
        print("\n".join(errors))
        print(f"{len(errors)} problem(s). Nothing written.")
        sys.exit(1)

    logo = brand.get("logo_url") or ""
    if logo and not args.no_logo_check and not logo_ok(logo):
        print(f"WARNING: logo not reachable at {logo}. The header has no logo.")
        logo = ""
    elif not logo:
        print("WARNING: brand file has no logo_url. The header has no logo.")
    Path(args.out).write_text(Renderer(brand, logo).document(content))
    header = Path(args.header_out or args.out + ".header.json")
    header.write_text(json.dumps(header_requests(brand, logo, content["date"]), indent=1))
    print(f"wrote {header}: the requests for the page header")
    print(f"wrote {args.out} ({Path(args.out).stat().st_size} bytes), {len(content['datasets'])} dataset(s), logo: {'yes' if logo else 'no'}")


if __name__ == "__main__":
    main()
