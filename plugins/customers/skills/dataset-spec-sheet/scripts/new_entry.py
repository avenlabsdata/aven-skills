"""Write a new Draft entry of the dataset catalog in Notion from a dataset of the content file.

    python3 new_entry.py dataset.json --out entry.json [--source "where the facts come from"]
                         [--volume "~1,100 camera-hours" --volume-as-of YYYY-MM-DD] [--today YYYY-MM-DD]

`dataset.json` is one dataset: a `dataset` of the content file, the output of `new_dataset.py`, or a
file with {"dataset": {...}}. The script writes `entry.json`:

    {"properties": {...}, "content": "..."}

Give `properties` and `content` to the Notion `create-pages` tool, with the catalog data source of
the config file as the parent. The entry has the status Draft. It has the five headings that
`catalog_entry.py` reads: Description, Technical Specs, Available Metadata, Samples, Internal notes.

The script copies the name, the data type, the content kind, the description, the Technical Specs
rows, each breakdown table (a table block whose title starts with "Breakdown") and the metadata list.
It does not copy a price, a delivery time, a customer name, a block
with another title, or a sample link. It leaves the field Partners empty.
Standard library only.
"""
import argparse
import datetime
import json
import re
import sys
from pathlib import Path

import spec_rows

SPECS_TITLE, METADATA_TITLE = "Technical Specs", "Available Metadata"
NO_SAMPLES = "Available upon request"
LINK_RE = re.compile(r"https?://|\]\(")


def cell(text):
    """One table cell: no line break, and no pipe that Notion reads as a column."""
    return re.sub(r"\s+", " ", str(text)).strip().replace("|", "\\|")


def block(dataset, title):
    return next((b for b in dataset.get("blocks") or [] if (b.get("title") or "").strip().lower() == title.lower()), None)


def render(dataset, source, today):
    """Return (content, errors) for one dataset."""
    errors = []
    specs, metadata = block(dataset, SPECS_TITLE), block(dataset, METADATA_TITLE)
    if not specs or not specs.get("rows"):
        errors.append(f"the dataset has no '{SPECS_TITLE}' block with rows")
    if not metadata or not metadata.get("items"):
        errors.append(f"the dataset has no '{METADATA_TITLE}' block with items")
    description = dataset.get("description") or ""
    paragraphs = [description] if isinstance(description, str) else list(description)
    if not any(str(p).strip() for p in paragraphs):
        errors.append("the dataset has no description")
    if errors:
        return None, errors

    is_samples = lambda row: spec_rows.key(row[0]) == spec_rows.SAMPLES
    rows = [row for row in specs["rows"] if row and not is_samples(row)]
    samples = next((next((c for c in row[1:] if str(c).strip()), "") for row in specs["rows"] if row and is_samples(row)), "")
    if not samples or LINK_RE.search(samples):  # a sample link can be for one customer only
        samples = NO_SAMPLES
    columns = specs.get("columns") if specs.get("type") == "table" and specs.get("columns") else ["Spec", "Value"]
    width = len(columns)

    out = ["## Description", ""]
    for p in paragraphs:
        out += [str(p).strip(), ""]
    out += [f"## {SPECS_TITLE}", "", "| " + " | ".join(cell(c) for c in columns) + " |", "| " + " | ".join(["---"] * width) + " |"]
    for row in rows:
        cells = [cell(c) for c in row] + [""] * (width - len(row))
        out.append("| " + " | ".join(cells[:width]) + " |")
    for extra in dataset.get("blocks") or []:
        title = (extra.get("title") or "").strip()
        if not title.lower().startswith("breakdown") or extra.get("type") != "table" or not extra.get("rows"):
            continue
        cols = extra.get("columns") or []
        out += ["", f"## {title}", "", "| " + " | ".join(cell(c) for c in cols) + " |", "| " + " | ".join(["---"] * len(cols)) + " |"]
        out += ["| " + " | ".join(cell(c) for c in row) + " |" for row in extra["rows"]]
        if extra.get("note"):
            note = extra["note"] if isinstance(extra["note"], str) else " ".join(extra["note"])
            out += ["", note.strip()]
    out += ["", f"## {METADATA_TITLE}", ""]
    if metadata.get("intro"):
        out += [str(metadata["intro"]).strip(), ""]
    for item in metadata["items"]:
        if isinstance(item, dict):
            out.append(f"- {item.get('text', '').strip()}")
            out += [f"  - {str(sub).strip()}" for sub in item.get("items") or []]
        else:
            out.append(f"- {str(item).strip()}")
    out += ["", "## Samples", "", samples, "", "## Internal notes", "", "The skill never copies this section into a customer doc.", ""]
    out.append(f"- The dataset specs skill made this draft on {today}, when it made a spec doc for a dataset that was not in the catalog.")
    if source:
        out.append(f"- Source of the values: {source}")
    out.append("- The field Partners is empty. Fill it.")
    out.append("- Confirm each value before the status is Approved.")
    return "\n".join(out), []


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("dataset", help="JSON file with one dataset")
    ap.add_argument("--out", required=True, help="JSON file to write with the properties and the content of the entry")
    ap.add_argument("--source", help="where the facts come from, for the internal notes. No customer name")
    ap.add_argument("--volume", help="the current volume, when the user confirmed it")
    ap.add_argument("--volume-as-of", help="the date of the volume, YYYY-MM-DD")
    ap.add_argument("--today", help="date to use as today, YYYY-MM-DD (for tests)")
    args = ap.parse_args()
    data = json.loads(Path(args.dataset).read_text())
    dataset = data.get("dataset") or (data.get("datasets") or [data])[0]
    today = args.today or datetime.date.today().isoformat()

    errors = []
    name = str(dataset.get("name") or "").strip()
    kind = dataset.get("data_type")
    if not name:
        errors.append("the dataset has no name")
    if kind not in list(spec_rows.load()) + [spec_rows.OTHER]:
        errors.append(f"the data type '{kind}' is not known")
    content_kind = dataset.get("content_kind")
    if content_kind is not None and content_kind not in spec_rows.CONTENT_KINDS:
        errors.append(f"the content kind '{content_kind}' is not known")
    if args.volume and not args.volume_as_of:
        errors.append("a volume needs --volume-as-of, the date of the volume")
    content, more = render(dataset, args.source, today)
    errors += more
    if errors:
        for e in errors:
            print(f"ERROR   {e}")
        print(f"{len(errors)} problem(s). Nothing written.")
        sys.exit(1)

    properties = {"Dataset": name, "Data type": kind, "Status": "Draft",
                  "date:Last reviewed:start": today, "date:Last reviewed:is_datetime": 0}
    if content_kind:
        properties["Content kind"] = content_kind
    if args.volume:
        properties.update({"Current volume": args.volume.strip(), "date:Volume as of:start": args.volume_as_of, "date:Volume as of:is_datetime": 0})
    Path(args.out).write_text(json.dumps({"properties": properties, "content": content}, indent=1, ensure_ascii=False))
    print(f"wrote {args.out}: a Draft entry for '{name}', data type '{kind}'. The field Partners is empty.")


if __name__ == "__main__":
    main()
