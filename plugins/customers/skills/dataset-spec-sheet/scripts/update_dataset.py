"""Write the Docs requests that update a dataset section of a spec doc from a dataset file.

    python3 update_dataset.py doc.json dataset.json [more.json ...] --out requests.json

`doc.json` is the result of the Docs `read_doc` tool, saved to a file. Each dataset file is a
`dataset` of the content file: the output of `catalog_entry.py`, or a file with {"datasets": [...]}.
The script finds the section of each dataset by its heading. It compares the section with the file
and writes the requests that make the doc the same as the file:

- The description.
- The cells of each table. A row is found by its label, the text of its first cell. A row that is
  in the file and not in the doc is added below the last row of the table. A row of the doc that
  has only "To be confirmed" values and is not in the file is a placeholder: the first new row
  replaces it.
- The items of each list, in order. Items are added or removed at the end of the list.
- The volume cell of the summary table, when the file has a volume.

The script changes text only. It does not change a heading, the order of rows, a row that is in the
doc and not in the file, or a block that is not in the doc. It prints each of these. Run
`fix_format.py` after it, on a new read, until that script writes 0 requests.
Send the requests in one `update_doc` call, in the order of the file: the last change in the doc is
first, so that each index stays correct. Standard library only.
"""
import argparse
import json
import re
import sys
from pathlib import Path

HEADING_2, HEADING_3 = "HEADING_2", "HEADING_3"


def u16(text):
    return len(text.encode("utf-16-le")) // 2


def plain(text):
    text = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r"\1", text)
    return text.replace("**", "").strip()


def text_of(element):
    return "".join(r.get("textRun", {}).get("content", "") for r in element.get("paragraph", {}).get("elements", []))


def cell_text(cell):
    return "".join(text_of(p) for p in cell["content"]).strip()


def norm(text):
    return re.sub(r"\s+", " ", re.sub(r"^\d+\.\s*", "", text)).strip().lower()


class Changes:
    """Collect changes with the index where each one starts. The requests go out with the last index first."""

    def __init__(self, tab_id):
        self.tab = tab_id
        self.items, self.notes = [], []

    def at(self, index):
        return {"index": index, "tabId": self.tab} if self.tab else {"index": index}

    def span(self, start, end):
        return {"startIndex": start, "endIndex": end, "tabId": self.tab} if self.tab else {"startIndex": start, "endIndex": end}

    def replace(self, paragraph, new, what):
        """Replace the text of one paragraph. The new text keeps the style of the old text."""
        start, end = paragraph["startIndex"], paragraph["endIndex"] - 1  # without the newline
        old = text_of(paragraph).rstrip("\n")
        new = plain(new)
        if old.strip() == new:
            return
        if end - start < 1:  # an empty paragraph
            requests = [{"insertText": {"location": self.at(start), "text": new}}]
        else:
            # Put the new text after the first character, so that it has the style of the old text.
            # Then remove the rest of the old text, and then the first character.
            requests = [{"insertText": {"location": self.at(start + 1), "text": new}},
                        {"deleteContentRange": {"range": self.span(start + 1 + u16(new), end + u16(new))}},
                        {"deleteContentRange": {"range": self.span(start, start + 1)}}]
            if end - start == 1:
                requests.pop(1)
        self.items.append((start, requests))
        self.notes.append(f"{what}: '{old.strip()[:40]}' -> '{new[:40]}'")

    def add_rows(self, table_el, rows, what):
        """Add rows below the last row of a table and fill them."""
        table = table_el["table"]
        width, start = table["columns"], table_el["startIndex"]
        row_end = table["tableRows"][-1]["endIndex"]
        location = {"index": start, "tabId": self.tab} if self.tab else {"index": start}
        requests, moved = [], 0
        for n, cells in enumerate(rows):
            cells = [plain(c) for c in cells] + [""] * (width - len(cells))
            requests.append({"insertTableRow": {"tableCellLocation": {"tableStartLocation": location, "rowIndex": table["rows"] - 1 + n, "columnIndex": 0},
                                                "insertBelow": True}})
            base = row_end + moved
            for c in reversed(range(width)):
                if cells[c]:
                    requests.append({"insertText": {"location": self.at(base + 2 + 2 * c), "text": cells[c]}})
            moved += 1 + 2 * width + sum(u16(c) for c in cells)
            self.notes.append(f"{what}: new row '{cells[0][:40]}'")
        self.items.append((row_end, requests))

    def add_items(self, last_paragraph, texts, what):
        """Add list items after the last item of a list. A new item has the level of the last item."""
        at = last_paragraph["endIndex"] - 1
        text = "".join("\n" + plain(t) for t in texts)
        self.items.append((at, [{"insertText": {"location": self.at(at), "text": text}}]))
        self.notes += [f"{what}: new item '{plain(t)[:40]}'" for t in texts]

    def remove(self, paragraphs, what):
        """Remove paragraphs, each with the newline before it."""
        start, end = paragraphs[0]["startIndex"] - 1, paragraphs[-1]["endIndex"] - 1
        self.items.append((start, [{"deleteContentRange": {"range": self.span(start, end)}}]))
        self.notes += [f"{what}: removed item '{text_of(p).strip()[:40]}'" for p in paragraphs]

    def requests(self):
        return [r for _, group in sorted(self.items, key=lambda item: -item[0]) for r in group]


def sections(body):
    """Return {dataset name: [elements of the section]}, in the order of the doc."""
    out, name = {}, None
    for el in body:
        style = el.get("paragraph", {}).get("paragraphStyle", {}).get("namedStyleType")
        if style == HEADING_2:
            name = norm(text_of(el))
            out[name] = []
        elif name is not None:
            out[name].append(el)
    return out


def flat_items(items):
    out = []
    for item in items:
        out += [item] if isinstance(item, str) else [item["text"]] + list(item.get("items", []))
    return out


def update_table(changes, table_el, block, where):
    table = table_el["table"]
    rows = block["rows"] if block["type"] == "facts" else [[c.upper() for c in block["columns"]]] + block["rows"]
    have = {norm(cell_text(r["tableCells"][0])): r for r in table["tableRows"]}
    new_rows = []
    for row in rows:
        found = have.get(norm(plain(row[0])))
        if not found:
            new_rows.append(row)
            continue
        for c, text in enumerate(row):
            if c < len(found["tableCells"]):
                changes.replace(found["tableCells"][c]["content"][0], text, f"{where}, row '{plain(row[0])[:30]}'")
    wanted = {norm(plain(r[0])) for r in rows}
    for label, found in have.items():
        if label in wanted:
            continue
        values = [cell_text(c) for c in found["tableCells"][1:]]
        if new_rows and values and all(v.lower() == "to be confirmed" for v in values):
            # a row with open values only is a placeholder: use it for the first new row
            row = new_rows.pop(0)
            for c, text in enumerate(row):
                if c < len(found["tableCells"]):
                    changes.replace(found["tableCells"][c]["content"][0], text, f"{where}, row '{plain(row[0])[:30]}'")
        else:
            changes.notes.append(f"NOT CHANGED {where}: the row '{label}' is in the doc and not in the file")
    if new_rows:
        changes.add_rows(table_el, new_rows, where)


def update_list(changes, paragraphs, block, where):
    texts = flat_items(block["items"])
    for paragraph, text in zip(paragraphs, texts):
        changes.replace(paragraph, text, where)
    if len(texts) > len(paragraphs) and paragraphs:
        changes.add_items(paragraphs[-1], texts[len(paragraphs):], where)
    elif len(paragraphs) > len(texts) and texts:
        changes.remove(paragraphs[len(texts):], where)


def update(changes, elements, dataset):
    """Compare one section of the doc with one dataset."""
    name = dataset["name"]
    # the description: the paragraphs before the first block heading
    first_block = next((i for i, el in enumerate(elements) if el.get("paragraph", {}).get("paragraphStyle", {}).get("namedStyleType") == HEADING_3), len(elements))
    intro = [el for el in elements[:first_block] if "paragraph" in el and text_of(el).strip()]
    description = dataset["description"] if isinstance(dataset["description"], list) else [dataset["description"]]
    for paragraph, text in zip(intro, description):
        changes.replace(paragraph, text, f"{name}, description")
    if len(intro) != len(description):
        changes.notes.append(f"NOT CHANGED {name}: the description has {len(intro)} paragraph(s) in the doc and {len(description)} in the file")
    # the blocks, by heading
    blocks, title = {}, None
    for el in elements[first_block:]:
        if el.get("paragraph", {}).get("paragraphStyle", {}).get("namedStyleType") == HEADING_3:
            title = norm(text_of(el))
            blocks[title] = []
        elif title is not None:
            blocks[title].append(el)
    for block in dataset.get("blocks") or []:
        where = f"{name}, {block.get('title', block['type'])}"
        found = blocks.get(norm(block.get("title", "")))
        if found is None:
            changes.notes.append(f"NOT CHANGED {where}: the doc has no block with this heading")
            continue
        kind = block["type"]
        if kind in ("table", "facts"):
            table_el = next((el for el in found if "table" in el), None)
            if table_el is None:
                changes.notes.append(f"NOT CHANGED {where}: the doc has no table below this heading")
            else:
                update_table(changes, table_el, block, where)
        elif kind == "list":
            items = [el for el in found if el.get("paragraph", {}).get("bullet") and text_of(el).strip()]
            lead = [el for el in found if "paragraph" in el and not el["paragraph"].get("bullet") and text_of(el).strip()]
            if block.get("intro") and lead:
                changes.replace(lead[0], block["intro"], where)
            elif block.get("intro") and items:
                changes.notes.append(f"NOT CHANGED {where}: the doc has no line before the list. Add it by hand: '{block['intro']}'")
            if items:
                update_list(changes, items, block, where)
            else:
                changes.notes.append(f"NOT CHANGED {where}: the doc has no list below this heading")
        elif kind == "text":
            paragraphs = [el for el in found if "paragraph" in el and text_of(el).strip()]
            for paragraph, text in zip(paragraphs, block["paragraphs"]):
                changes.replace(paragraph, text, where)


def update_summary(changes, body, dataset, volume):
    """Put the volume in the summary row of the dataset."""
    for el in body:
        if el.get("paragraph", {}).get("paragraphStyle", {}).get("namedStyleType") == HEADING_2:
            return
        if "table" in el and norm(cell_text(el["table"]["tableRows"][0]["tableCells"][0])) == "dataset":
            for row in el["table"]["tableRows"][1:]:
                if norm(cell_text(row["tableCells"][0])) == norm(dataset["name"]) and len(row["tableCells"]) > 1:
                    changes.replace(row["tableCells"][1]["content"][0], volume, f"summary, row '{dataset['name'][:30]}'")
            return


def load_datasets(paths):
    out = []
    for path in paths:
        data = json.loads(Path(path).read_text())
        if isinstance(data, dict) and "datasets" in data:
            out += [(d, d.get("_volume") or "") for d in data["datasets"]]
        elif isinstance(data, dict) and "dataset" in data:
            out.append((data["dataset"], (data.get("volume") or {}).get("text") or ""))
        else:
            out.append((data, ""))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("doc", help="result of the Docs read_doc tool, saved to a file")
    ap.add_argument("datasets", nargs="+", help="dataset files: the output of catalog_entry.py, or {\"datasets\": [...]}")
    ap.add_argument("--out", required=True, help="JSON file to write with the revision and the requests")
    args = ap.parse_args()
    raw = json.loads(Path(args.doc).read_text())
    content = raw.get("content", raw)
    tab = content["tabs"][0] if content.get("tabs") else {"documentTab": content}
    body = tab["documentTab"]["body"]["content"]
    tab_id = (tab.get("tabProperties") or {}).get("tabId") if len(content.get("tabs") or []) > 1 else None
    found = sections(body)
    changes = Changes(tab_id)
    missing = []
    for dataset, volume in load_datasets(args.datasets):
        if norm(dataset["name"]) not in found:
            missing.append(dataset["name"])
            continue
        update(changes, found[norm(dataset["name"])], dataset)
        if volume:
            update_summary(changes, body, dataset, volume)
    if missing:
        sys.exit(f"ERROR   the doc has no dataset with this name: {', '.join(missing)}. Nothing written.")
    requests = changes.requests()
    Path(args.out).write_text(json.dumps({"revisionId": content.get("revisionId"), "requests": requests}, separators=(",", ":")))
    for note in changes.notes:
        print(("" if note.startswith("NOT CHANGED") else "CHANGE  ") + note)
    print(f"{len(requests)} request(s) written to {args.out}. Revision: {content.get('revisionId')}")
    if requests:
        print("Send them in one update_doc call, in the order of the file. Then run fix_format.py on a new read.")


if __name__ == "__main__":
    main()
