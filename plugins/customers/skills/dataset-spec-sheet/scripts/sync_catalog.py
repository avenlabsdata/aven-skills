"""Compare a spec doc with the dataset catalog in Notion, and write the catalog edits that the user approves.

    python3 sync_catalog.py compare doc.md entry.txt [more.txt ...] --out plan.json [--match "Doc name=Entry name"]
    python3 sync_catalog.py apply plan.json --approve update 7 9 [--skip 3] --out edits.json [--volume-as-of YYYY-MM-DD]

`doc.md` is the result of the Drive `read_file_content` tool for the doc, saved to a file. Each
`entry.txt` is the result of the Notion `fetch` tool for one catalog entry, saved to a file.

`compare` changes nothing. It finds the section of each entry in the doc by the dataset name and
prints one numbered line for each difference, in three groups:

- UPDATE: a plain difference in the description, a Technical Specs row, a breakdown table, the
  metadata list or the samples text.
- DECIDE: a difference that can be a mistake or can be true for one customer only: a volume, a
  number, a text that became much shorter, a row or a list item that is not in the doc. Apply one
  of these only when the user names its number.
- SKIP: a difference that the script never writes to the catalog. The doc has "To be confirmed"
  where the catalog has a value. The doc has a sample link. The doc has data with no field in the
  catalog, for example a price.

`apply` writes `edits.json` for the lines that the user approved: for each entry, the properties to
set and the `content_updates` (`old_str`, `new_str`) for the Notion `update-page` tool. `--approve
update` approves each line of the group UPDATE. A number approves one line. `apply` sets the date
Last reviewed of each entry that it changes. It never changes the status, the data type or the
section "Internal notes". Standard library only.
"""
import argparse
import datetime
import difflib
import json
import re
import sys
from pathlib import Path

import catalog_entry
import spec_rows

UPDATE, DECIDE, SKIP = "UPDATE", "DECIDE", "SKIP"
OPEN_RE = re.compile(r"^\s*(?:to be confirmed|to be determined|tbc|tbd)?\.?\s*$", re.IGNORECASE)
NUM_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")
LINK_RE = re.compile(r"https?://|\]\(")
SYNCED = ("technical specs", "available metadata")


def clean(text):
    """Remove the comment marks, the Markdown escapes and the bold marks of a Drive export."""
    text = re.sub(r"<comment_(?:start|end) id=[^>]*>", "", str(text))
    return re.sub(r"&#\d+;", " ", text.replace("\\", "").replace("**", "")).strip()


def squash(text):
    return re.sub(r"\s+", " ", str(text)).strip()


def name_key(text):
    return squash(re.sub(r"^\d+\.\s*", "", text)).lower()


def is_open(text):
    return bool(OPEN_RE.match(text))


def numbers(text):
    return sorted(n.replace(",", "") for n in NUM_RE.findall(text))


def cells_of(line):
    line = re.sub(r"<comment_(?:start|end) id=[^>]*>", "", line).strip()
    return [clean(c) for c in re.split(r"(?<!\\)\|", line.strip("|"))]


def is_rule(cells):
    return all(re.fullmatch(r":?-+:?", c) for c in cells if c) and any(cells)


# ---------- the doc ----------

def read_doc(raw):
    """Return (title, summary rows, datasets) of a Drive export. A dataset has `name`, `description` and `blocks`."""
    title = ""
    try:
        data = json.loads(raw)
        raw, title = data.get("fileContent", raw), data.get("title", "")
    except (ValueError, AttributeError):
        pass
    summary, datasets, dataset, block = [], [], None, None
    for line in raw.splitlines():
        text = clean(line)
        heading = re.match(r"(?:\d+\.\s+)?(#+)\s+(.*\S)", text)
        if heading and len(heading.group(1)) == 2:
            dataset = {"name": squash(re.sub(r"^\d+\.\s*", "", heading.group(2))), "description": [], "blocks": {}}
            datasets.append(dataset)
            block = None
        elif heading and len(heading.group(1)) >= 3 and dataset:
            block = {"title": squash(heading.group(2)), "paragraphs": [], "rows": [], "items": []}
            dataset["blocks"][block["title"].lower()] = block
        elif heading or not text:
            continue
        elif text.startswith("|"):
            cells = cells_of(line)
            if is_rule(cells) or not any(cells):
                continue
            (block["rows"] if block else summary if not dataset else []).append(cells)
        elif re.match(r"[-*]\s+", text):
            if block:
                block["items"].append(squash(re.sub(r"^[-*]\s+", "", text)))
        elif block:
            block["paragraphs"].append(squash(text))
        elif dataset:
            dataset["description"].append(squash(text))
    return title, summary, datasets


def summary_volumes(summary):
    """Return {dataset key: (volume, other values that are not open)} from the summary table."""
    header = next((r for r in summary if r and r[0].strip().lower() == "dataset"), None)
    if not header:
        return {}
    column = next((i for i, c in enumerate(header) if "volume" in c.lower()), None)
    out = {}
    for row in summary:
        if row is header:
            continue
        other = [header[i].title() for i, c in enumerate(row) if i not in (0, column) and i < len(header) and not is_open(c)]
        out[name_key(row[0])] = (row[column] if column is not None and column < len(row) else "", other)
    return out


# ---------- the entry ----------

def read_entry(raw):
    """Return an entry: its properties, the lines of its content, and its sections as lists of line numbers."""
    try:
        raw = json.loads(raw).get("text", raw)
    except (ValueError, AttributeError):
        pass
    properties, _ = catalog_entry.parse(raw)
    body = re.search(r"<content>\n?(.*?)\n?</content>", raw, re.DOTALL)
    lines = (body.group(1) if body else "").split("\n")
    sections, name = {}, None
    for i, line in enumerate(lines):
        heading = re.match(r"\s*#{1,4}\s+(.*)", line)
        if heading:
            name = catalog_entry.unescape(re.sub(r"[*_]", "", heading.group(1))).lower()
            sections[name] = []
        elif name:
            sections[name].append(i)
    url = properties.get("url") or ""
    return {"name": catalog_entry.unescape(properties.get("Dataset") or ""), "url": url, "properties": properties,
            "lines": lines, "sections": sections}


def entry_paragraphs(entry, section):
    out = []
    for i in entry["sections"].get(section, []):
        text = entry["lines"][i].strip()
        if text and not text.startswith(("|", "-", "*", "<")):
            out.append((i, catalog_entry.unescape(text)))
    return out


def entry_rows(entry, section):
    """Return (columns, rows). A row is (line number, cells)."""
    rows = []
    for i in entry["sections"].get(section, []):
        text = entry["lines"][i].strip()
        if text.startswith("|"):
            cells = [catalog_entry.unescape(c) for c in re.split(r"(?<!\\)\|", text.strip("|"))]
            if not all(re.fullmatch(r":?-+:?", c) for c in cells):
                rows.append((i, cells))
        elif rows:
            break
    return (rows[0][1], rows[1:]) if rows else ([], [])


def entry_items(entry, section):
    """Return the list items of a section: (line number, indent, text)."""
    out = []
    for i in entry["sections"].get(section, []):
        found = re.match(r"(\s*)[-*]\s+(.*)", entry["lines"][i])
        if found:
            out.append((i, found.group(1), catalog_entry.unescape(found.group(2))))
    return out


# ---------- compare ----------

def group_of(old, new):
    """Return (group, reason) for a text that changed from `old` to `new`."""
    if is_open(new) and not is_open(old):
        return SKIP, "the doc has no value here. The catalog keeps its value"
    if is_open(old):
        return UPDATE, "first value"
    if numbers(old) != numbers(new):
        return DECIDE, "a number changed"
    if len(new) < 0.6 * len(old):
        return DECIDE, "the text is much shorter"
    return UPDATE, ""


def row_line(cells):
    return "| " + " | ".join(c.replace("|", "\\|") for c in cells) + " |"


class Plan:
    def __init__(self):
        self.lines = []

    def add(self, group, entry, field, old, new, reason="", ops=None, properties=None):
        self.lines.append({"id": len(self.lines) + 1, "group": group, "dataset": entry["name"] if entry else "", "entry": entry["url"] if entry else "",
                           "field": field, "old": old, "new": new, "reason": reason, "ops": ops or [], "properties": properties or {}})


def compare_description(plan, entry, doc):
    have = entry_paragraphs(entry, "description")
    want = doc["description"]
    if [squash(t) for _, t in have] == want:
        return
    if len(have) != len(want) or not have:
        plan.add(SKIP, entry, "Description", f"{len(have)} paragraph(s)", f"{len(want)} paragraph(s)",
                 "the number of paragraphs is different. Change the description in Notion by hand")
        return
    for (i, old), new in zip(have, want):
        if squash(old) != new:
            group, reason = group_of(old, new)
            plan.add(group, entry, "Description", old, new, reason, [{"op": "replace", "line": i, "text": new}])


def compare_specs(plan, entry, block, section="technical specs", title="Technical Specs", header=None):
    """Compare the rows of one table of the doc with the same table of the entry. Return the samples value of the doc."""
    columns, have = entry_rows(entry, section)
    want = block["rows"]
    if header is None:
        header = bool(want) and len(want[0]) > 2  # a Technical Specs table with one column for each variant has a header row
    if header:
        want = want[1:]
    is_samples = lambda cells: spec_rows.key(cells[0]) == spec_rows.SAMPLES
    samples = next((next((c for c in r[1:] if c), "") for r in want if is_samples(r)), None)
    want = [r for r in want if not is_samples(r)]
    have = [(i, cells) for i, cells in have if not is_samples(cells)]
    if want and columns and len(want[0]) != len(columns):
        plan.add(SKIP, entry, title, f"{len(columns)} columns", f"{len(want[0])} columns",
                 "the number of columns is different. Change the table in Notion by hand")
        return samples
    found = {spec_rows.key(cells[0]): (i, cells) for i, cells in have}
    in_doc = set()
    last = have[-1][0] if have else None
    for row in want:
        key = spec_rows.key(row[0])
        in_doc.add(key)
        field = f"{title} / {row[0]}"
        if key not in found:
            if last is None:
                plan.add(SKIP, entry, field, "", " | ".join(row[1:]), "the catalog has no table. Add the row in Notion by hand")
            else:
                plan.add(UPDATE, entry, field, "", " | ".join(row[1:]), "new row", [{"op": "after", "line": last, "text": row_line(row)}])
            continue
        i, cells = found[key]
        old, new = [squash(c) for c in cells[1:]], [squash(c) for c in row[1:]]
        if old == new:
            continue
        lost = [n for o, n in zip(old, new) if is_open(n) and not is_open(o)]
        if lost and len(old) > 1:
            group, reason = DECIDE, "a value became 'To be confirmed'"
        else:
            group, reason = group_of(" | ".join(old), " | ".join(new))
        plan.add(group, entry, field, " | ".join(old), " | ".join(new), reason, [{"op": "replace", "line": i, "text": row_line([cells[0]] + new)}])
    for i, cells in have:
        if spec_rows.key(cells[0]) not in in_doc:
            plan.add(DECIDE, entry, f"{title} / {cells[0]}", " | ".join(cells[1:]), "(no row)", "the row is not in the doc",
                     [{"op": "delete", "line": i}])
    return samples


def compare_breakdown(plan, entry, key, block):
    """Compare one breakdown table of the doc, and the sentence below it, with the entry."""
    title = block["title"]
    if key not in entry["sections"]:
        plan.add(SKIP, entry, title, "(no section)", f"{max(len(block['rows']) - 1, 0)} row(s)",
                 "the catalog has no section with this heading. Add the section in Notion by hand")
        return
    compare_specs(plan, entry, block, key, title, header=True)
    have, want = entry_paragraphs(entry, key), block["paragraphs"]
    if have and want and squash(have[0][1]) != want[0]:
        group, reason = group_of(have[0][1], want[0])
        plan.add(group, entry, f"{title} / note", have[0][1], want[0], reason, [{"op": "replace", "line": have[0][0], "text": want[0]}])
    elif bool(have) != bool(want):
        plan.add(SKIP, entry, f"{title} / note", have[0][1] if have else "(none)", want[0] if want else "(none)",
                 "one side has no sentence below the table. Change it in Notion by hand")


def compare_metadata(plan, entry, block):
    have = entry_items(entry, "available metadata")
    want = block["items"]
    field = "Available Metadata"
    intro_have = entry_paragraphs(entry, "available metadata")
    intro_want = block["paragraphs"]
    if intro_have and intro_want and squash(intro_have[0][1]) != intro_want[0]:
        group, reason = group_of(intro_have[0][1], intro_want[0])
        plan.add(group, entry, f"{field} / first line", intro_have[0][1], intro_want[0], reason,
                 [{"op": "replace", "line": intro_have[0][0], "text": intro_want[0]}])
    elif bool(intro_have) != bool(intro_want):
        plan.add(SKIP, entry, f"{field} / first line", intro_have[0][1] if intro_have else "(none)", intro_want[0] if intro_want else "(none)",
                 "one side has no first line. Change it in Notion by hand")
    if not have:
        if want:
            plan.add(SKIP, entry, field, "(no list)", f"{len(want)} item(s)", "the catalog has no list. Add it in Notion by hand")
        return
    old_texts = [squash(t).lower() for _, _, t in have]
    matcher = difflib.SequenceMatcher(None, old_texts, [w.lower() for w in want], autojunk=False)
    for tag, a1, a2, b1, b2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        olds, news = list(have[a1:a2]), list(want[b1:b2])
        if tag == "replace":  # an item whose text changed is one line, not a removed item and a new item
            for new in list(news):
                ratio = lambda item: difflib.SequenceMatcher(None, squash(item[2]).lower(), new.lower()).ratio()
                best = max(olds, key=ratio, default=None)
                if best and (ratio(best) >= 0.6 or len(olds) == len(news) == 1):
                    olds.remove(best)
                    news.remove(new)
                    group, reason = group_of(best[2], new)
                    plan.add(group, entry, f"{field} / item", best[2], new, reason, [{"op": "replace", "line": best[0], "text": f"{best[1]}- {new}"}])
        for i, _, old in olds:
            plan.add(DECIDE, entry, f"{field} / item", old, "(no item)", "the item is not in the doc", [{"op": "delete", "line": i}])
        for new in news:
            if a1 > 0:
                i, indent, _ = have[a1 - 1]
                op = {"op": "after", "line": i, "text": f"{indent}- {new}"}
            else:
                i, indent, _ = have[0]
                op = {"op": "before", "line": i, "text": f"{indent}- {new}"}
            plan.add(UPDATE, entry, f"{field} / item", "", new, "new item", [op])


def compare_samples(plan, entry, samples):
    if samples is None:
        return
    have = entry_paragraphs(entry, "samples")
    old = " ".join(squash(t) for _, t in have)
    if squash(samples) == old:
        return
    if LINK_RE.search(samples):
        plan.add(SKIP, entry, "Samples", old, samples, "the doc has a sample link. A link can be for one customer only")
    elif len(have) != 1:
        plan.add(SKIP, entry, "Samples", old, samples, "the section Samples does not have one paragraph. Change it in Notion by hand")
    else:
        group, reason = group_of(old, squash(samples))
        plan.add(group, entry, "Samples", old, squash(samples), reason, [{"op": "replace", "line": have[0][0], "text": squash(samples)}])


def compare(doc_raw, entry_raws, matches):
    title, summary, datasets = read_doc(doc_raw)
    entries = [read_entry(raw) for raw in entry_raws]
    volumes = summary_volumes(summary)
    by_name = {name_key(d["name"]): d for d in datasets}
    plan, notes, used = Plan(), [], set()
    for entry in entries:
        key = name_key(matches.get(name_key(entry["name"]), entry["name"]))
        doc = by_name.get(key)
        if not doc:
            notes.append(f"the entry '{entry['name']}' has no section in the doc")
            continue
        used.add(key)
        if name_key(doc["name"]) != name_key(entry["name"]):
            plan.add(DECIDE, entry, "Dataset name", entry["name"], doc["name"], "the name is different", properties={"Dataset": doc["name"]})
        compare_description(plan, entry, doc)
        samples = None
        if "technical specs" in doc["blocks"]:
            samples = compare_specs(plan, entry, doc["blocks"]["technical specs"])
        else:
            notes.append(f"'{doc['name']}': the doc has no block Technical Specs")
        if "available metadata" in doc["blocks"]:
            compare_metadata(plan, entry, doc["blocks"]["available metadata"])
        else:
            notes.append(f"'{doc['name']}': the doc has no block Available Metadata")
        compare_samples(plan, entry, samples)
        for b_key, b_block in doc["blocks"].items():
            if spec_rows.is_extra_table(b_key):
                compare_breakdown(plan, entry, b_key, b_block)
        volume, other = volumes.get(key, ("", []))
        old = catalog_entry.unescape(entry["properties"].get("Current volume") or "")
        if volume and not is_open(volume) and squash(volume) != squash(old):
            plan.add(DECIDE, entry, "Current volume", old, squash(volume), "a volume can be for one customer only",
                     properties={"Current volume": squash(volume)})
        no_field = [b["title"] for k, b in doc["blocks"].items() if k not in SYNCED and not spec_rows.is_extra_table(k)] + other
        if no_field:
            plan.add(SKIP, entry, "Not in the catalog", "", ", ".join(no_field), "the catalog has no field for these")
    rest = [doc["name"] for key, doc in by_name.items() if key not in used]
    if rest:
        notes.append("these datasets of the doc have no entry in this comparison: " + "; ".join(rest)
                     + ". For a new dataset, use 'Move a dataset to the catalog'")
    return {"doc_title": title, "lines": plan.lines, "notes": notes,
            "entries": {e["url"]: {"name": e["name"], "lines": e["lines"]} for e in entries}}


def window(old, new, width=110, context=30):
    """Return the two texts for the list. A long text shows only the part that is different, with some text around it."""
    if max(len(old), len(new)) <= width:
        return old, new
    start = 0
    while start < min(len(old), len(new)) and old[start] == new[start]:
        start += 1
    end = 0
    while end < min(len(old), len(new)) - start and old[-1 - end] == new[-1 - end]:
        end += 1
    start, end = max(0, start - context), max(0, end - context)
    cut = lambda text: ("..." if start else "") + text[start:len(text) - end][:width * 2] + ("..." if end else "")
    return cut(old), cut(new)


def show(plan):
    for group, head in ((UPDATE, "UPDATE: plain differences"), (DECIDE, "DECIDE: not applied unless the user names the number"),
                        (SKIP, "SKIP: never written to the catalog")):
        lines = [line for line in plan["lines"] if line["group"] == group]
        print(f"\n{head} ({len(lines)})")
        for line in lines:
            print(f"  {line['id']:>3}  {line['dataset']} / {line['field']}" + (f"  [{line['reason']}]" if line["reason"] else ""))
            if line["old"] or line["new"]:
                old, new = window(line["old"], line["new"])
                print(f"         catalog: {old or '(empty)'}")
                print(f"         doc:     {new or '(empty)'}")
    for note in plan["notes"]:
        print(f"NOTE  {note}")


# ---------- apply ----------

def hunks(lines, ops):
    """Return the `content_updates` that make the changes of `ops` to `lines`."""
    before, after, replace, delete = {}, {}, {}, set()
    for op in ops:
        i = op["line"]
        if op["op"] == "replace":
            replace[i] = op["text"]
        elif op["op"] == "delete":
            delete.add(i)
        else:
            (after if op["op"] == "after" else before).setdefault(i, []).append(op["text"])
    changed = sorted(set(before) | set(after) | set(replace) | delete)
    new_of = lambda i: before.get(i, []) + ([] if i in delete else [replace.get(i, lines[i])]) + after.get(i, [])
    content, updates, n = "\n".join(lines), [], 0
    while n < len(changed):
        a = b = changed[n]
        while n + 1 < len(changed) and changed[n + 1] == b + 1:
            n += 1
            b = changed[n]
        n += 1
        new = [t for i in range(a, b + 1) for t in new_of(i)]
        # Notion finds `old_str` as text. Add lines until the text is in the entry one time only, and the new text is not empty.
        while content.count("\n".join(lines[a:b + 1])) != 1 or not new or not "".join(lines[a:b + 1]).strip():
            if a > 0:
                a -= 1
                new.insert(0, lines[a])
            elif b + 1 < len(lines):
                b += 1
                new.append(lines[b])
            else:
                break
        updates.append({"old_str": "\n".join(lines[a:b + 1]), "new_str": "\n".join(new)})
    return updates


def apply(plan, approve, skip, today, volume_as_of):
    """Return (edits, errors) for the approved lines of a plan."""
    by_id = {line["id"]: line for line in plan["lines"]}
    chosen, errors = set(), []
    for word in approve:
        if word.lower() == "update":
            chosen |= {i for i, line in by_id.items() if line["group"] == UPDATE}
        elif word.isdigit() and int(word) in by_id:
            chosen.add(int(word))
        else:
            errors.append(f"'{word}' is not 'update' and not the number of a line")
    for word in skip:
        if not (word.isdigit() and int(word) in by_id):
            errors.append(f"'{word}' is not the number of a line")
    chosen -= {int(word) for word in skip if word.isdigit()}
    for i in sorted(chosen):
        if by_id[i]["group"] == SKIP:
            errors.append(f"line {i} is in the group SKIP. The script never writes it to the catalog")
    if errors:
        return None, errors
    edits = []
    for url, entry in plan["entries"].items():
        mine = [by_id[i] for i in sorted(chosen) if by_id[i]["entry"] == url]
        if not mine:
            continue
        properties = {}
        for line in mine:
            properties.update(line["properties"])
        if "Current volume" in properties and volume_as_of:
            properties.update({"date:Volume as of:start": volume_as_of, "date:Volume as of:is_datetime": 0})
        properties.update({"date:Last reviewed:start": today, "date:Last reviewed:is_datetime": 0})
        edits.append({"dataset": entry["name"], "page_id": url, "lines": [line["id"] for line in mine], "properties": properties,
                      "content_updates": hunks(entry["lines"], [op for line in mine for op in line["ops"]]),
                      "volume_changed": "Current volume" in properties})
    return edits, []


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="command", required=True)
    c = sub.add_parser("compare", help="list the differences. Changes nothing")
    c.add_argument("doc", help="result of the Drive read_file_content tool for the doc, saved to a file")
    c.add_argument("entries", nargs="+", help="results of the Notion fetch tool, one file for each catalog entry")
    c.add_argument("--match", action="append", default=[], metavar="DOC=ENTRY", help="the doc section DOC is the entry ENTRY, when the names are different")
    c.add_argument("--out", required=True, help="plan file to write")
    a = sub.add_parser("apply", help="write the Notion edits for the approved lines")
    a.add_argument("plan", help="plan file from `compare`")
    a.add_argument("--approve", nargs="+", required=True, help="'update' for each line of the group UPDATE, and line numbers")
    a.add_argument("--skip", nargs="+", default=[], help="line numbers to leave out")
    a.add_argument("--volume-as-of", help="the date of an approved volume, YYYY-MM-DD")
    a.add_argument("--today", help="date to use as today, YYYY-MM-DD (for tests)")
    a.add_argument("--out", required=True, help="edits file to write")
    args = ap.parse_args()

    if args.command == "compare":
        matches = {}
        for pair in args.match:
            doc_name, _, entry_name = pair.partition("=")
            matches[name_key(entry_name)] = doc_name
        plan = compare(Path(args.doc).read_text(), [Path(p).read_text() for p in args.entries], matches)
        Path(args.out).write_text(json.dumps(plan, indent=1, ensure_ascii=False))
        print(f"doc: {plan['doc_title'] or args.doc}")
        show(plan)
        count = lambda group: sum(line["group"] == group for line in plan["lines"])
        print(f"\nwrote {args.out}: {count(UPDATE)} UPDATE, {count(DECIDE)} DECIDE, {count(SKIP)} SKIP. Nothing changed in Notion.")
        return

    plan = json.loads(Path(args.plan).read_text())
    today = args.today or datetime.date.today().isoformat()
    edits, errors = apply(plan, args.approve, args.skip, today, args.volume_as_of)
    if errors:
        for e in errors:
            print(f"ERROR   {e}")
        print(f"{len(errors)} problem(s). Nothing written.")
        sys.exit(1)
    Path(args.out).write_text(json.dumps({"entries": edits}, indent=1, ensure_ascii=False))
    for edit in edits:
        print(f"{edit['dataset']}: lines {', '.join(map(str, edit['lines']))}; {len(edit['content_updates'])} content update(s); "
              f"properties {', '.join(edit['properties'])}")
        if edit["volume_changed"] and not args.volume_as_of:
            print("WARNING the volume changes and 'Volume as of' does not. Ask the user for the date of the volume and give --volume-as-of")
    print(f"wrote {args.out}: {len(edits)} entry(ies) to change")


if __name__ == "__main__":
    main()
