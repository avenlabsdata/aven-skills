"""Write the Docs requests that add dataset sections at the end of a spec doc that exists.

    python3 add_dataset.py doc.json dataset.json [more.json ...] --out requests.json

`doc.json` is the result of the Docs `read_doc` tool, saved to a file. Each dataset file is a
`dataset` of the content file: the output of `catalog_entry.py` or `new_dataset.py`, or a file with
{"datasets": [...]}. The script writes `requests.json`: {"revisionId": ..., "requests": [...]}.
Send the requests in one `update_doc` call, with `writeControl.requiredRevisionId` set to that
revision. Then run `fix_format.py` on a new read until it writes 0 requests: this script adds the
text and the tables, and `fix_format.py` sets the fonts, the colors, the lines and the widths.

The new sections go after the last paragraph of the doc. The number of a new dataset continues the
numbers in the doc. When the doc has a summary table, the script adds one row to it for each new
dataset: the name, the volume of the catalog when the file has one, and "To be confirmed" in the
other cells. `--summary-only` adds only the rows, for datasets that are in the doc with no row.
The script does not change text that exists. It does not make links: a link in a value stays as text.
Standard library only.
"""
import argparse
import json
import re
import sys
from pathlib import Path

HEADING_2, HEADING_3, NORMAL = "HEADING_2", "HEADING_3", "NORMAL_TEXT"


def u16(text):
    """Length of the text in UTF-16 code units, the unit of a Docs index."""
    return len(text.encode("utf-16-le")) // 2


def plain(text):
    """Remove the marks for bold and for a link. The requests add plain text."""
    text = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r"\1 (\2)", text)
    return text.replace("**", "")


class Writer:
    """Collect the requests that append paragraphs, lists and tables at the end of the doc body."""

    def __init__(self, end_index, tab_id):
        self.cursor = end_index - 1  # before the newline that ends the last paragraph
        self.tab = tab_id
        self.empty = False  # True when the cursor is in an empty paragraph, for example after a table
        self.inserts, self.styles, self.bullets = [], [], []

    def at(self, index):
        return {"index": index, "tabId": self.tab} if self.tab else {"index": index}

    def span(self, start, end):
        return {"startIndex": start, "endIndex": end, "tabId": self.tab} if self.tab else {"startIndex": start, "endIndex": end}

    def paragraph(self, text, style=NORMAL):
        """Add one paragraph. Return its range, with the newline that ends it."""
        text = plain(text)
        lead = "" if self.empty else "\n"
        self.inserts.append({"insertText": {"location": self.at(self.cursor), "text": lead + text}})
        start = self.cursor + len(lead)
        self.cursor = start + u16(text)
        self.empty = False
        if style != NORMAL:  # a new paragraph has the style of the last paragraph of the doc, which is normal text
            self.styles.append({"updateParagraphStyle": {"range": self.span(start, self.cursor + 1), "paragraphStyle": {"namedStyleType": style},
                                                         "fields": "namedStyleType"}})
        return start, self.cursor + 1

    def bullet_list(self, items):
        """Add a list. A nested item has a tab before it: Docs makes the level from the tabs."""
        first = last = None
        for item in items:
            entries = [(0, item)] if isinstance(item, str) else [(0, item["text"])] + [(1, sub) for sub in item.get("items", [])]
            for level, text in entries:
                start, end = self.paragraph("\t" * level + text)
                first, last = (start if first is None else first), end
        if first is not None:
            self.bullets.append({"createParagraphBullets": {"range": self.span(first, last), "bulletPreset": "BULLET_DISC_CIRCLE_SQUARE"}})

    def table(self, rows, header):
        """Add a table and fill it. `rows` is a list of rows of cell text. The first row is bold when `header` is True."""
        height, width = len(rows), max(len(r) for r in rows)
        self.inserts.append({"insertTable": {"rows": height, "columns": width, "location": self.at(self.cursor)}})
        start = self.cursor + 1  # Docs adds a newline before the table
        cell_at = lambda r, c: start + 3 + r * (1 + 2 * width) + 2 * c  # the paragraph of an empty cell
        cells = [(r, c, plain(text)) for r, row in enumerate(rows) for c, text in enumerate(row) if text]
        for r, c, text in reversed(cells):  # the last cell first, so that the index of each earlier cell stays correct
            self.inserts.append({"insertText": {"location": self.at(cell_at(r, c)), "text": text}})
        moved = 0
        for r, c, text in cells:
            if header and r == 0:
                begin = cell_at(r, c) + moved
                self.styles.append({"updateTextStyle": {"range": self.span(begin, begin + u16(text)), "textStyle": {"bold": True}, "fields": "bold"}})
            moved += u16(text)
        if header:
            location = {"index": start, "tabId": self.tab} if self.tab else {"index": start}
            self.styles.append({"pinTableHeaderRows": {"tableStartLocation": location, "pinnedHeaderRowsCount": 1}})
        self.cursor = start + 2 + height * (1 + 2 * width) + moved  # in the empty paragraph after the table
        self.empty = True

    def requests(self):
        # Docs removes the tabs of a nested item when it makes the bullets. Make the last list first,
        # so that the ranges of the earlier lists stay correct.
        return self.inserts + self.styles + list(reversed(self.bullets))


OPEN = "To be confirmed"


def text_of(element):
    return "".join(r.get("textRun", {}).get("content", "") for r in element.get("paragraph", {}).get("elements", []))


def find_summary(body):
    """Return the summary table: the first table before the first dataset heading, with a header cell "Dataset"."""
    for el in body:
        if el.get("paragraph", {}).get("paragraphStyle", {}).get("namedStyleType") == HEADING_2:
            return None
        if "table" in el:
            first = el["table"]["tableRows"][0]["tableCells"][0]
            if "".join(text_of(p) for p in first["content"]).strip().lower() == "dataset":
                return el
    return None


def summary_rows(table_el, rows, tab_id):
    """Return (requests, moved): the requests that add rows below the last row of the summary table, and the
    number of index units that the content after the table moves."""
    table = table_el["table"]
    width, start = table["columns"], table_el["startIndex"]
    row_end = table["tableRows"][-1]["endIndex"]
    location = {"index": start, "tabId": tab_id} if tab_id else {"index": start}
    at = lambda index: {"index": index, "tabId": tab_id} if tab_id else {"index": index}
    requests, moved = [], 0
    for n, cells in enumerate(rows):
        cells = (cells + [OPEN] * width)[:width]
        requests.append({"insertTableRow": {"tableCellLocation": {"tableStartLocation": location, "rowIndex": table["rows"] - 1 + n, "columnIndex": 0},
                                            "insertBelow": True}})
        base = row_end + moved  # the new row starts where the last row ended
        for c in reversed(range(width)):  # the last cell first
            requests.append({"insertText": {"location": at(base + 2 + 2 * c), "text": plain(cells[c])}})
        moved += 1 + 2 * width + sum(u16(plain(c)) for c in cells)
    return requests, moved


def add(writer, dataset, number):
    """Add one dataset: the heading, the description and each block."""
    name = dataset["name"]
    writer.paragraph(f"{number}. {name}" if number else name, HEADING_2)
    description = dataset["description"]
    for text in ([description] if isinstance(description, str) else description):
        writer.paragraph(text)
    for block in dataset.get("blocks") or []:
        if block.get("title"):
            writer.paragraph(block["title"], HEADING_3)
        if block.get("intro"):
            writer.paragraph(block["intro"])
        kind = block["type"]
        if kind == "table":
            writer.table([[c.upper() for c in block["columns"]]] + block["rows"], header=True)
        elif kind == "facts":
            writer.table(block["rows"], header=False)
        elif kind == "list":
            writer.bullet_list(block["items"])
        elif kind == "text":
            for text in block["paragraphs"]:
                writer.paragraph(text)
        if block.get("note"):
            writer.paragraph(block["note"])


def load_datasets(paths):
    out = []
    for path in paths:
        data = json.loads(Path(path).read_text())
        if isinstance(data, dict) and "datasets" in data:
            out += data["datasets"]
        elif isinstance(data, dict) and "dataset" in data:
            out.append(dict(data["dataset"], _volume=(data.get("volume") or {}).get("text") or ""))
        else:
            out.append(data)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("doc", help="result of the Docs read_doc tool, saved to a file")
    ap.add_argument("datasets", nargs="+", help="dataset files: the output of catalog_entry.py or new_dataset.py, or {\"datasets\": [...]}")
    ap.add_argument("--out", required=True, help="JSON file to write with the revision and the requests")
    ap.add_argument("--summary-only", action="store_true", help="add only the rows of the summary table, for datasets that are in the doc")
    args = ap.parse_args()
    raw = json.loads(Path(args.doc).read_text())
    content = raw.get("content", raw)
    tab = content["tabs"][0] if content.get("tabs") else {"documentTab": content}
    body = tab["documentTab"]["body"]["content"]
    # a doc with one tab needs no tab id in a request
    tab_id = (tab.get("tabProperties") or {}).get("tabId") if len(content.get("tabs") or []) > 1 else None
    last = body[-1].get("paragraph") or {}
    if last.get("paragraphStyle", {}).get("namedStyleType", NORMAL) != NORMAL or last.get("bullet"):
        sys.exit("ERROR   the last paragraph of the doc is a heading or a list item. Add an empty paragraph of normal text at the end. Nothing written.")
    headings = ["".join(r.get("textRun", {}).get("content", "") for r in el["paragraph"]["elements"]).strip() for el in body
                if el.get("paragraph", {}).get("paragraphStyle", {}).get("namedStyleType") == HEADING_2]
    number_of = {re.sub(r"^\d+\.\s*", "", h).lower(): (re.match(r"^(\d+)\.", h) or [None, ""])[1] for h in headings}
    datasets = load_datasets(args.datasets)
    summary = find_summary(body)
    listed = set()
    if summary:
        for row in summary["table"]["tableRows"][1:]:
            listed.add(re.sub(r"^\d+\.\s*", "", "".join(text_of(p) for p in row["tableCells"][0]["content"]).strip()).lower())
    count = len(headings)
    numbered = count + len(datasets) > 1

    if args.summary_only:
        if not summary:
            sys.exit("ERROR   the doc has no summary table. Nothing written.")
        missing = [d["name"] for d in datasets if d["name"].lower() not in number_of]
        if missing:
            sys.exit(f"ERROR   the doc has no dataset with this name: {', '.join(missing)}. Nothing written.")
        todo = [d for d in datasets if d["name"].lower() not in listed]
        rows = [[(number_of[d["name"].lower()] + ". " if number_of[d["name"].lower()] else "") + d["name"], d.get("_volume") or OPEN] for d in todo]
        requests, _ = summary_rows(summary, rows, tab_id) if rows else ([], 0)
    else:
        repeated = [d["name"] for d in datasets if d["name"].lower() in number_of]
        if repeated:
            sys.exit(f"ERROR   the doc has a dataset with this name: {', '.join(repeated)}. Nothing written.")
        rows = [[(f"{count + i}. " if numbered else "") + d["name"], d.get("_volume") or OPEN] for i, d in enumerate(datasets, 1)]
        requests, moved = summary_rows(summary, rows, tab_id) if summary else ([], 0)
        writer = Writer(body[-1]["endIndex"] + moved, tab_id)  # the rows of the summary are before the new sections
        for i, dataset in enumerate(datasets, 1):
            add(writer, dataset, count + i if numbered else 0)
        requests += writer.requests()
    Path(args.out).write_text(json.dumps({"revisionId": content.get("revisionId"), "requests": requests}, separators=(",", ":")))
    print(f"{len(requests)} request(s) written to {args.out} for {len(datasets)} dataset(s). Revision: {content.get('revisionId')}")
    print("Send them in one update_doc call. Then run fix_format.py on a new read until it writes 0 requests.")
    if count == 1 and not re.match(r"^\d+\.", headings[0]):
        print(f"NOTE    the heading '{headings[0]}' has no number. Add '1. ' to it by hand.")
    if summary:
        print(f"INFO    {len(rows)} row(s) added to the summary table. The price and the delivery time are open: ask the user.")
    else:
        print("NOTE    the doc has no summary table.")


if __name__ == "__main__":
    main()
