"""Convert one entry of the dataset catalog in Notion to a dataset for the content file.

    python3 catalog_entry.py entry.txt --out dataset.json [--today YYYY-MM-DD] [--max-age-days 90] [--allow-draft]

`entry.txt` is the result of the Notion `fetch` tool for one catalog entry, saved to a file. The script
reads the properties and these sections of the entry: Description, Technical Specs, Available Metadata,
Samples. It never reads the section "Internal notes".
A section whose heading starts with "Breakdown" is a breakdown table: a table, and one sentence below it
that says what the shares cover. A section whose heading starts with "Technical Specs by" (for example
"Technical Specs by Source") is a table with one row for each source. Each one becomes a table block
after Technical Specs.

It writes `dataset.json`:

    {"dataset": {...}, "volume": {"text": ..., "as_of": ...}, "partners": [...], "warnings": [...]}

`dataset` has `name`, `data_type`, `description` and the blocks Technical Specs and Available Metadata.
It has `content_kind` when the entry has the field Content kind (`open-world` or `scripted`).
Add the blocks Available Hours and Availability and Delivery Timing from the user. `volume` is the
volume in the catalog. Use it only after the user confirms it.
`partners` is the field Partners of the entry. It is internal. It is never in `dataset`. Use it only as
names that a customer doc must not have: one name on each line of the `--forbid` file of `build_doc.py`
and `review_doc.py`.

Exit code 1 when the entry cannot be used: the status is not Approved, or a section is missing.
Exit code 0 with warnings when the entry is old or its rows are not the standard rows.
Standard library only.
"""
import argparse
import datetime
import json
import re
import sys
from pathlib import Path

import spec_rows

SECTIONS = ("description", "technical specs", "available metadata", "samples")
INTERNAL = "internal notes"
SPECS_TITLE, METADATA_TITLE = "Technical Specs", "Available Metadata"
NO_SAMPLES = "Available upon request"
BREAKDOWN = "breakdown"  # a section whose heading starts with this word is a breakdown table
TITLES = {}  # the heading of each section as it is written, by its lower-case name


def unescape(text):
    """Remove the Markdown escapes that Notion adds, for example before "~"."""
    return re.sub(r"\\([\\~*_|\[\]()#.!<>`-])", r"\1", text).strip()


def parse(raw):
    """Return (properties, sections) of a fetched entry. `sections` maps a lower-case heading to its lines."""
    try:
        raw = json.loads(raw).get("text", raw)  # the tool result is JSON with the page in "text"
    except (ValueError, AttributeError):
        pass
    found = re.search(r"<properties>\s*(\{.*?\})\s*</properties>", raw, re.DOTALL)
    properties = json.loads(found.group(1)) if found else {}
    body = re.search(r"<content>(.*?)</content>", raw, re.DOTALL)
    sections, name = {}, None
    TITLES.clear()
    for line in (body.group(1) if body else raw).splitlines():
        heading = re.match(r"\s*#{1,4}\s+(.*)", line)
        if heading:
            title = unescape(re.sub(r"[*_]", "", heading.group(1)))
            name = title.lower()
            TITLES[name] = title
            sections[name] = []
        elif name:
            sections[name].append(line)
    return properties, sections


def paragraphs(lines):
    """Return the plain paragraphs of a section. Tables, lists and Notion blocks are not paragraphs."""
    out = []
    for line in lines:
        text = line.strip()
        if text and not text.startswith(("|", "-", "*", "<")):
            out.append(unescape(text))
    return out


def table(lines):
    """Return (columns, rows) of the first pipe table in a section, or (None, None)."""
    rows = []
    for line in lines:
        text = line.strip()
        if text.startswith("|"):
            cells = [unescape(c) for c in re.split(r"(?<!\\)\|", text.strip("|"))]
            if not all(re.fullmatch(r":?-+:?", c) for c in cells):  # not the line under the header row
                rows.append(cells)
        elif rows:
            break
    return (rows[0], rows[1:]) if rows else (None, None)


def items(lines):
    """Return the list of a section in the form of a `list` block: strings, and {"text", "items"} for a nested list."""
    out = []
    for line in lines:
        found = re.match(r"(\s*)[-*]\s+(.*)", line)
        if not found:
            continue
        text = unescape(found.group(2))
        if found.group(1) and out:  # an indented item belongs to the item before it
            if isinstance(out[-1], str):
                out[-1] = {"text": out[-1], "items": []}
            out[-1]["items"].append(text)
        else:
            out.append(text)
    return out


def convert(properties, sections, today, max_age, allow_draft):
    """Return (result, errors). `result` has the dataset, the volume and the warnings."""
    errors, warnings = [], []
    name = unescape(properties.get("Dataset") or "")
    kind = properties.get("Data type") or ""
    status = properties.get("Status") or ""
    if not name:
        errors.append("the entry has no name in the field Dataset")
    if status != "Approved":
        (warnings if allow_draft else errors).append(f"the status is '{status or 'empty'}', not 'Approved'")
    templates = spec_rows.load()
    if kind not in templates and kind != spec_rows.OTHER:
        errors.append(f"the field Data type is '{kind or 'empty'}'. Use one of {', '.join(list(templates) + [spec_rows.OTHER])}")
    content_kind = (properties.get("Content kind") or "").strip() or None
    if content_kind is not None and content_kind not in spec_rows.CONTENT_KINDS:
        errors.append(f"the field Content kind is '{content_kind}'. Use one of {', '.join(spec_rows.CONTENT_KINDS)}, or leave it empty")
        content_kind = None
    for section in SECTIONS:
        if section not in sections:
            errors.append(f"the entry has no section '{section.title()}'")

    reviewed = properties.get("date:Last reviewed:start")
    if not reviewed:
        warnings.append("the entry has no date in Last reviewed")
    else:
        age = (today - datetime.date.fromisoformat(reviewed[:10])).days
        if age > max_age:
            warnings.append(f"the entry was last reviewed {age} days ago ({reviewed[:10]}). Ask the owner to review it")

    description = paragraphs(sections.get("description", []))
    if "description" in sections and not description:
        errors.append("the section 'Description' has no text")
    columns, rows = table(sections.get("technical specs", []))
    if "technical specs" in sections and not rows:
        errors.append("the section 'Technical Specs' has no table")
    metadata = items(sections.get("available metadata", []))
    if "available metadata" in sections and not metadata:
        errors.append("the section 'Available Metadata' has no list")
    if errors:
        return None, errors

    samples = " ".join(paragraphs(sections.get("samples", []))) or NO_SAMPLES
    rows = [r for r in rows if spec_rows.key(r[0]) != spec_rows.SAMPLES]
    if len(columns) == 2:  # one variant: a facts block
        specs = {"type": "facts", "title": SPECS_TITLE, "rows": [r[:2] for r in rows] + [["Samples", samples]]}
    else:  # one column for each variant
        specs = {"type": "table", "title": SPECS_TITLE, "columns": columns, "rows": rows + [["Samples", samples]]}
    if kind != spec_rows.OTHER:
        problems, extras = spec_rows.check(kind, [r[0] for r in specs["rows"]], templates, content_kind)
        warnings += [f"Technical Specs: {p}" for p in problems]
        warnings += [f"Technical Specs: the row '{e}' is not in the standard rows" for e in extras]

    breakdowns = []
    for section in sections:
        if not spec_rows.is_extra_table(section):
            continue
        title = TITLES.get(section, section.title())
        b_columns, b_rows = table(sections[section])
        if not b_rows:
            warnings.append(f"the section '{title}' has no table. It is not in the dataset")
            continue
        note = " ".join(paragraphs(sections[section]))
        if not note and section.startswith(BREAKDOWN):
            warnings.append(f"the section '{title}' has no sentence below the table that says what the shares cover (all data, or which part)")
        breakdowns.append({"type": "table", "title": title, "columns": b_columns, "rows": b_rows, **({"note": note} if note else {})})

    block = {"type": "list", "title": METADATA_TITLE, "items": metadata}
    intro = paragraphs(sections.get("available metadata", []))
    if intro:
        block["intro"] = intro[0]
    dataset = {"name": name, "data_type": kind, "description": description[0] if len(description) == 1 else description,
               "blocks": [specs] + breakdowns + [block]}
    if content_kind:
        dataset["content_kind"] = content_kind
    volume = {"text": unescape(properties.get("Current volume") or ""), "as_of": (properties.get("date:Volume as of:start") or "")[:10]}
    partners = properties.get("Partners") or []
    if isinstance(partners, str):  # Notion gives a multi-select as a JSON list in a string
        try:
            partners = json.loads(partners)
        except ValueError:
            partners = [partners]
    if volume["text"] and not volume["as_of"]:
        warnings.append("the volume has no date in Volume as of")
    return {"dataset": dataset, "volume": volume, "partners": [unescape(str(p)) for p in partners], "warnings": warnings}, []


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("entry", help="result of the Notion fetch tool for one catalog entry, saved to a file")
    ap.add_argument("--out", required=True, help="JSON file to write")
    ap.add_argument("--today", help="date to use as today, YYYY-MM-DD (for tests)")
    ap.add_argument("--max-age-days", type=int, default=90, help="warn when the entry was reviewed longer ago (default 90)")
    ap.add_argument("--allow-draft", action="store_true", help="use an entry that is not Approved, with a warning")
    args = ap.parse_args()
    today = datetime.date.fromisoformat(args.today) if args.today else datetime.date.today()
    properties, sections = parse(Path(args.entry).read_text())
    result, errors = convert(properties, sections, today, args.max_age_days, args.allow_draft)
    if errors:
        for e in errors:
            print(f"ERROR   {e}")
        print(f"{len(errors)} problem(s). Nothing written.")
        sys.exit(1)
    Path(args.out).write_text(json.dumps(result, indent=1))
    for w in result["warnings"]:
        print(f"WARNING {w}")
    volume = result["volume"]
    if volume["text"]:
        print(f"INFO    volume in the catalog: {volume['text']} (as of {volume['as_of'] or 'no date'}). Ask the user to confirm it.")
    if result["partners"]:
        print(f"INFO    {len(result['partners'])} partner name(s) in the entry. Put them in the --forbid file. Do not write them in the doc.")
    print(f"wrote {args.out}: '{result['dataset']['name']}', {len(result['warnings'])} warning(s)")


if __name__ == "__main__":
    main()
