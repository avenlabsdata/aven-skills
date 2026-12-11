"""Review a dataset spec sheet for errors that a script can find.

    python3 review_doc.py content.json [--forbid names.txt] [--customer NAME] [--other-customers names.txt]
    python3 review_doc.py --markdown doc.md [--forbid names.txt] [--customer NAME] [--other-customers names.txt]

The first form reads a content file. The second form reads the text of a Google Doc that exists
(the Markdown that the Drive `read_file_content` tool returns, saved to a file).

Checks: totals in tables, shares that must add to 100%, unit price times volume against the total price,
summary rows against dataset headings, repeated row labels, partner names, internal references, open fields,
the customer name and the date.

Exit code 1 when there is an ERROR. REVIEW lines need a person or Claude to decide. Standard library only.
This script does not find contradictions in the text. `references/review.md` covers those.
"""
import argparse
import datetime
import json
import re
import sys

import spec_rows
from pathlib import Path

NUM_RE = re.compile(r"(?<![\w.])\$?(\d[\d,]*(?:\.\d+)?)")
RANGE_RE = re.compile(r"\d\s*(?:–|-|to)\s*\$?\d")
APPROX_RE = re.compile(r"~|about|approx|around|\bup to\b", re.IGNORECASE)
PRICE_RE = re.compile(r"\$\s*([\d,]+(?:\.\d+)?)\s*/\s*([A-Za-z][A-Za-z -]*)")
MONEY_RE = re.compile(r"\$\s*([\d,]+(?:\.\d+)?)")
TIME_RE = re.compile(r"\b(?:weeks?|wks?|days?|months?|signature)\b", re.IGNORECASE)
OPEN_RE = re.compile(r"to be confirmed|to be determined|\bTBC\b|\bTBD\b", re.IGNORECASE)
CLAIM_RE = re.compile(r"\b(?:(?:is|are|were|was) measured|measured (?:on|by|from)|reported figures?|files we hold|reviewed to date|in progress with)\b", re.IGNORECASE)
INTERNAL = [
    (r"s3://[^\s)]+", "bucket path"),
    (r"[\w.+-]+@[\w-]+\.[\w.-]+", "email address"),
    (r"https?://[^\s)]*(?:slack\.com|notion\.so|notion\.com|atlassian\.net|docs\.google\.com|drive\.google\.com|github\.com)[^\s)]*", "internal link"),
    (r"(?<![\w/])/(?:home|Users|mnt|tmp)/[^\s)]+", "local file path"),
    (r"\b(?:audit|blocker|landmine|vendor question|rfp answer)s?\b", "internal review word"),
]


def clean(text):
    """Remove the Markdown escapes and marks of a Drive export."""
    return re.sub(r"&#\d+;", " ", str(text).replace("\\", "").replace("**", "")).strip()


def numbers(cell):
    return [float(n.replace(",", "")) for n in NUM_RE.findall(cell)]


def tables_from_content(content):
    """Yield (where, columns, rows) for each table, and return all text through `texts`."""
    if content.get("summary"):
        yield "summary", content["summary"].get("columns") or [], content["summary"].get("rows") or []
    for d, dataset in enumerate(content.get("datasets") or [], 1):
        for block in dataset.get("blocks") or []:
            if block.get("type") == "table":
                yield f"dataset {d} ({dataset.get('name')}) / {block.get('title') or 'table'}", block.get("columns") or [], block.get("rows") or []


def tables_from_markdown(text):
    """Yield (where, columns, rows) for each pipe table. The heading above a table names it."""
    heading, rows = "start of document", []

    def flush():
        body = [r for r in rows if any(c for c in r)]
        if len(body) > 1:
            yield heading, body[0], body[1:]

    for line in text.splitlines() + [""]:
        line = line.strip()
        if line.startswith("|"):
            cells = [clean(c) for c in line.strip("|").split("|")]
            if not all(re.fullmatch(r":?-+:?", c) for c in cells if c):
                rows.append(cells)
            continue
        yield from flush()
        rows = []
        m = re.match(r"(?:\d+\.\s+)?#+\s+(.*\S)", line)
        if m:
            heading = clean(m.group(1))
    yield from flush()


def column_checks(where, columns, rows):
    """Totals down each column, and shares that must add to 100%."""
    out = []
    total = next((r for r in rows if r and re.match(r"total\b", r[0], re.IGNORECASE)), None)
    body = [r for r in rows if r is not total and len(r) == len(columns)]
    for c in range(1, len(columns)):
        cells = [r[c] for r in body]
        if len(cells) < 2 or any(RANGE_RE.search(x) for x in cells):
            continue
        values = [numbers(x) for x in cells]
        if all(x.strip().endswith("%") and len(v) == 1 for x, v in zip(cells, values)) and len(cells) >= 3:
            share = sum(v[0] for v in values)
            if abs(share - 100) > 1.5:
                out.append(("ERROR", f"{where}: column '{columns[c]}' adds to {share:g}%, not 100%"))
            continue
        if total is None or len(total) != len(columns):
            continue
        want = numbers(total[c])
        if not want or any(len(v) != len(want) for v in values):
            continue
        approx = any(APPROX_RE.search(x) for x in cells + [total[c]])
        for i, target in enumerate(want):
            got = sum(v[i] for v in values)
            allowed = max(target * (0.02 if approx else 0.002), len(cells) * 0.5)
            if abs(got - target) > allowed:
                part = f" (number {i + 1} in each cell)" if len(want) > 1 else ""
                out.append(("ERROR", f"{where}: column '{columns[c]}'{part}: rows add to {got:,.6g}, the total row says {target:,.6g}"))
    return out


def row_checks(where, columns, rows):
    """A column named Total must equal the sum of the number columns to its left.

    The columns that make the total are not always all of them (a table can also hold counts of files).
    The script tries each run of columns that ends at the Total column and keeps the run that fits the
    most rows. It reports the other rows only when the run fits half of the rows or more.
    """
    totals = [c for c, name in enumerate(columns) if re.match(r"total\b", name, re.IGNORECASE)]
    if len(totals) != 1 or totals[0] < 3:
        return []
    t = totals[0]
    usable = [r for r in rows if len(r) == len(columns) and numbers(r[t]) and not any(RANGE_RE.search(x) for x in r[1:])]
    best = (0, [])
    for start in range(1, t - 1):
        misses, fits = [], 0
        for row in usable:
            want, parts = numbers(row[t]), [numbers(x) for x in row[start:t]]
            if any(len(p) != len(want) for p in parts):
                continue
            approx = any(APPROX_RE.search(x) for x in row)
            bad = [(i, sum(p[i] for p in parts), target) for i, target in enumerate(want)
                   if abs(sum(p[i] for p in parts) - target) > max(target * (0.02 if approx else 0.002), 1)]
            fits += not bad
            misses += [(row[0], start, len(want), *b) for b in bad]
        if fits > best[0] or start == 1:
            best = (fits, misses)
    fits, misses = best
    if fits * 2 < len(usable) and t > 3:  # with one possible run (t == 3) there is nothing to guess
        return []
    out = []
    for label, start, width, i, got, target in misses:
        part = f" (number {i + 1} in each cell)" if width > 1 else ""
        names = " + ".join(f"'{c}'" for c in columns[start:t])
        out.append(("REVIEW", f"{where}: row '{label}'{part}: {names} add to {got:,.6g}, column '{columns[t]}' says {target:,.6g}"))
    return out


def price_checks(where, columns, rows):
    """Unit price times a volume in the same row must give the total price in that row."""
    out = []
    for row in rows:
        for c, cell in enumerate(row):
            price = PRICE_RE.search(cell)
            if not price:
                continue
            # the total is in the same cell as the unit price, or in a cell after it
            later = " ".join([cell[price.end():]] + list(row[c + 1:]))
            money = [float(m.replace(",", "")) for m in MONEY_RE.findall(later)]
            if not money:
                continue
            unit_price, unit, total = float(price.group(1).replace(",", "")), price.group(2).lower(), money[-1]
            # a delivery time ("1 to 3 weeks") is not a volume
            volumes = [n for i, x in enumerate(row) if i not in (0, c) and "$" not in x and not TIME_RE.search(x) for n in numbers(x)]
            candidates = set(volumes) | ({sum(volumes)} if len(volumes) > 1 else set())
            if "min" in unit:
                candidates |= {v * 60 for v in candidates}
            if not candidates:
                continue
            best = min(candidates, key=lambda v: abs(v * unit_price - total))
            if abs(best * unit_price - total) > total * 0.03:
                out.append(("ERROR", f"{where}: row '{row[0]}': ${unit_price:,.6g} per {unit.strip()} gives ${best * unit_price:,.0f} "
                                     f"for the nearest volume in the row ({best:,.6g}). The row says ${total:,.0f}."))
    return out


APPROX_WORD_RE = re.compile(r"\b(about|approximately|approx\.?|around|roughly)\s+(?=[$\d])", re.IGNORECASE)


def approx_word_checks(where, rows):
    """A table uses '~' before a number that is not exact, not a word such as 'About'."""
    return [("REVIEW", f"{where}: write '~' before a number that is not exact, not a word: {cell.strip()[:40]!r}")
            for row in rows for cell in row if APPROX_WORD_RE.search(cell)]


def label_checks(where, rows):
    seen, out = set(), []
    for row in rows:
        key = row[0].strip().lower() if row else ""
        if key and key in seen:
            out.append(("REVIEW", f"{where}: the label '{row[0]}' is in two rows"))
        seen.add(key)
    return out


def summary_checks(content):
    """Each summary row must name one dataset, in the same order."""
    summary, datasets = content.get("summary"), content.get("datasets") or []
    if not summary:
        return [("REVIEW", "no summary table, and the document has more than one dataset")] if len(datasets) > 1 else []
    strip = lambda s: re.sub(r"^\d+\.\s*", "", str(s)).strip().lower()
    listed, named = [strip(r[0]) for r in summary.get("rows") or [] if r], [strip(d.get("name", "")) for d in datasets]
    if listed != named:
        return [("ERROR", f"summary rows {listed} do not match the dataset headings {named}")]
    return []


SCHEMA_RE = re.compile(r"\b(?:file structure|folder structure|directory structure|schema|manifest|file layout)\b", re.IGNORECASE)


def heading_checks(headings):
    """The same heading two times in one dataset is usually a copy error. A spec sheet has no delivery schema."""
    out, seen = [], set()
    for scope, title in headings:
        if SCHEMA_RE.search(title):
            out.append(("REVIEW", f"the heading '{title}' is for a delivery schema. A spec sheet has descriptions and technical specs only"))
        key = (scope, title.strip().lower())
        if key in seen:
            out.append(("REVIEW", f"the heading '{title}' is used two times{' in ' + scope if scope else ''}"))
        seen.add(key)
    return out


MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
PREPARED_RE = re.compile(r"Prepared for\s+(.+?),\s*([A-Za-z]+\.?\s+\d{4})")


def customer_checks(customer, when, text, expected, others, today):
    """The customer name and the date of the doc. `customer` and `when` are None when the doc has no "Prepared for" line."""
    out = []
    if customer is None:
        return [("REVIEW", "no line 'Prepared for <customer>, <month year>': the customer and the date were not checked")]
    out.append(("INFO", f"the doc is prepared for '{customer}', dated '{when}'"))
    if expected and customer.strip().lower() != expected.strip().lower():
        out.append(("ERROR", f"the doc is prepared for '{customer}', not for '{expected}'"))
    for name in others:
        if name.lower() != customer.strip().lower() and re.search(rf"(?<![A-Za-z0-9]){re.escape(name)}(?![A-Za-z0-9])", text, re.IGNORECASE):
            out.append(("ERROR", f"the name of another customer, '{name}', is in the text"))
    m = re.fullmatch(r"([A-Za-z]+)\.?\s+(\d{4})", when.strip())
    month = next((i + 1 for i, name in enumerate(MONTHS) if m and name == m.group(1).lower()), None)
    if month is None:
        short = m and any(name.startswith(m.group(1).lower()) for name in MONTHS)
        out.append(("REVIEW", f"the date '{when}' is not a full month and a year, for example 'December 2026'" if short or not m
                    else f"the date '{when}' has no month that the script knows"))
        month = next((i + 1 for i, name in enumerate(MONTHS) if m and len(m.group(1)) >= 3 and name.startswith(m.group(1).lower())), None)
    if month and (int(m.group(2)), month) != (today.year, today.month):
        out.append(("REVIEW", f"the date is '{when}'. This month is {MONTHS[today.month - 1].title()} {today.year}."))
    return out


def title_checks(title, brand, customer, when):
    """The title of the Google Doc: "[<Customer>] <Company> Dataset Specs - <Month YYYY>"."""
    name = brand["default_title"].format(company=brand["company"])
    pattern = brand["doc_title"].format(customer="<Customer>", title=name, date="<Month YYYY>")
    m = re.fullmatch(r"\[(.+)\] " + re.escape(name) + r" - ([A-Za-z]+ \d{4})", title.strip())
    if not m:
        return [("REVIEW", f"the doc title '{title}' does not follow the standard: {pattern}")]
    out = []
    if customer and m.group(1).strip().lower() != customer.strip().lower():
        out.append(("ERROR", f"the doc title is for '{m.group(1)}', but the doc is prepared for '{customer}'"))
    if when and m.group(2).lower() != when.strip().lower():
        out.append(("REVIEW", f"the doc title has the date '{m.group(2)}', but the doc has '{when}'"))
    return out


def spec_checks_content(content):
    """The Technical Specs rows of each dataset against the standard rows of its data type."""
    out, templates = [], spec_rows.load()
    for d, dataset in enumerate(content.get("datasets") or [], 1):
        where, kind = f"dataset {d} ({dataset.get('name')}) / Technical Specs", dataset.get("data_type")
        for block in dataset.get("blocks") or []:
            if (block.get("title") or "").strip().lower() != "technical specs":
                continue
            if kind not in templates:
                out.append(("REVIEW", f"{where}: data type '{kind}' has no standard rows. The rows were not checked"))
                continue
            problems, extras = spec_rows.check(kind, [row[0] for row in block.get("rows") or [] if row], templates, dataset.get("content_kind"))
            out += [("ERROR", f"{where}: {p}") for p in problems]
            out += [("REVIEW", f"{where}: the row '{e}' is not in the standard rows for '{kind}'") for e in extras]
    return out


def spec_checks_markdown(tables):
    """The same check on the text of a Google Doc. The script finds the data type from the row labels."""
    out, templates = [], spec_rows.load()
    for where, columns, rows in tables:
        if where.strip().lower() != "technical specs":
            continue
        labels = [columns[0]] + [row[0] for row in rows if row]  # a table with no header row has its first row in `columns`
        kind = spec_rows.best_type(labels, templates)
        if not kind:
            out.append(("REVIEW", f"{where} (first row '{labels[0]}'): the rows fit no standard data type. The rows were not checked"))
            continue
        known = {spec_rows.key(row[0]) for row in templates[kind]["rows"]}
        if spec_rows.key(labels[0]) not in known:
            labels = labels[1:]  # the header row
        # The text of a doc does not give the content kind. A row that only open-world video can leave out gets its own line.
        problems, extras = spec_rows.check(kind, labels, templates, spec_rows.OPEN_WORLD)
        strict, _ = spec_rows.check(kind, labels, templates)
        name = f"{where} (data type '{kind}', first row '{labels[0]}')"
        out += [("REVIEW", f"{name}: {p}") for p in problems]
        left_out = [p.split("'")[1] for p in strict if p not in problems]
        if left_out:
            out.append(("REVIEW", f"{name}: the table has no row {', '.join(repr(r) for r in left_out)}. "
                                  "That is correct for open-world video only. Scripted or cinematic video must have these rows"))
        out += [("REVIEW", f"{name}: the row '{e}' is not in the standard rows") for e in extras]
    return out


def text_checks(text, forbidden):
    out = []
    for name in forbidden:
        hits = re.findall(rf"(?<![A-Za-z0-9]){re.escape(name)}(?![A-Za-z0-9])", text, re.IGNORECASE)
        if hits:
            out.append(("ERROR", f"partner name '{name}' is in the text ({len(hits)} time(s))"))
    for sentence in re.split(r'[.|\n"]', text):  # one sentence at a time: a pattern over the full text is slow on long lines
        if len(sentence) < 500 and CLAIM_RE.search(sentence):
            out.append(("REVIEW", f"claim about how a number was obtained: {sentence.strip()}"))
    for pattern, kind in INTERNAL:
        for hit in sorted(set(re.findall(pattern, text, re.IGNORECASE))):
            if "samples." in hit or "example.com" in hit:
                continue
            out.append(("REVIEW", f"{kind}: {hit}"))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("content", nargs="?", help="JSON content file")
    ap.add_argument("--markdown", help="text of a Google Doc, saved to a file")
    ap.add_argument("--forbid", help="file with one partner name per line")
    ap.add_argument("--customer", help="the customer that the doc is for")
    ap.add_argument("--other-customers", help="file with one customer name per line; a name that is not this customer is an error")
    ap.add_argument("--title", help="the title of the Google Doc, to check against the standard title")
    ap.add_argument("--brand", default=str(Path(__file__).resolve().parent.parent / "brand.json"))
    ap.add_argument("--today", help="YYYY-MM, for tests (default: this month)")
    args = ap.parse_args()
    if bool(args.content) == bool(args.markdown):
        ap.error("give a content file or --markdown, not both")

    findings = []
    if args.content:
        content = json.loads(Path(args.content).read_text())
        tables = list(tables_from_content(content))
        text = json.dumps(content, ensure_ascii=False)
        findings += summary_checks(content) + spec_checks_content(content)
        findings += heading_checks([(d.get("name", ""), b["title"]) for d in content.get("datasets") or []
                                    for b in d.get("blocks") or [] if b.get("title")])
    else:
        text = clean(re.sub(r"data:image/[^)\s]+", "", Path(args.markdown).read_text()))  # an image in the doc comes as a long data URI
        tables = list(tables_from_markdown(Path(args.markdown).read_text()))
        scope, headings = "", []
        for line in Path(args.markdown).read_text().splitlines():
            m = re.match(r"(?:\d+\.\s+)?(#+)\s+(.*\S)", line.strip())  # Drive writes a numbered heading as "1.  ## Name"
            if m and clean(m.group(2)):
                level, title = len(m.group(1)), clean(m.group(2))
                scope = title if level <= 2 else scope
                headings.append(("" if level <= 2 else scope, title))
        findings += heading_checks(headings) + spec_checks_markdown(tables)
    for where, columns, rows in tables:
        findings += column_checks(where, columns, rows) + row_checks(where, columns, rows)
        findings += price_checks(where, columns, rows) + label_checks(where, rows) + approx_word_checks(where, rows)
    if args.content:
        customer, when = content.get("customer"), content.get("date")
    else:
        found = PREPARED_RE.search(text)
        customer, when = (found.group(1), found.group(2)) if found else (None, None)
    others = [line.strip() for line in Path(args.other_customers).read_text().splitlines() if line.strip()] if args.other_customers else []
    today = datetime.date.fromisoformat(args.today + "-01") if args.today else datetime.date.today()
    findings += customer_checks(customer, when or "", text, args.customer, others, today)
    if args.title:
        findings += title_checks(args.title, json.loads(Path(args.brand).read_text()), customer, when)
    forbidden = []
    if args.forbid:
        forbidden = [line.strip() for line in Path(args.forbid).read_text().splitlines() if line.strip()]
    else:
        findings.append(("REVIEW", "no --forbid file: partner names were not checked"))
    findings += text_checks(text, forbidden)
    open_fields = len(OPEN_RE.findall(text))
    if open_fields:
        findings.append(("INFO", f"{open_fields} value(s) are open ('To be confirmed')"))

    order = {"ERROR": 0, "REVIEW": 1, "INFO": 2}
    for level, message in sorted(findings, key=lambda f: order[f[0]]):
        print(f"{level:6} {message}")
    errors = sum(1 for level, _ in findings if level == "ERROR")
    reviews = sum(1 for level, _ in findings if level == "REVIEW")
    print(f"{len(tables)} table(s) checked. {errors} error(s), {reviews} to review.")
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
