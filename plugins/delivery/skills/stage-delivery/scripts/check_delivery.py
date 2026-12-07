"""Check a staged delivery or sample set before it is shared, and write a receipt.

    python3 check_delivery.py s3://<delivery bucket>/<customer>/samples/<dataset>/<YYYY-MM-DD>/ --customer <customer> --kind sample
    python3 check_delivery.py <local dir> --dest s3://<delivery bucket>/... --customer <customer> --kind delivery   # before upload

Findings are BLOCK (the receipt fails) or REVIEW (look at each one and tell the owner). Checks: path layout, required files,
empty / junk / internal files, manifest against objects, partner names and internal references in keys, text files and
container tags, location tags in video, file integrity (every clip opens, decodes at its start and reads to its end, data files
are not cut off, byte-identical copies; integrity.py), and a requirements spec when `--spec` names one (spec.py; never applied by default). The receipt goes to the bucket as receipts/<customer>__<kind>__<dataset>__<date>.json and is what
record_delivery.py requires. A local-directory check never produces a receipt the tracker accepts.
"""
import argparse
import csv
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from pathlib import Path

import common as c
import integrity
import s3fast
import sources
import spec as reqspec

TEXT_EXT = {".md", ".txt", ".csv", ".tsv", ".json", ".jsonl", ".yaml", ".yml", ".xml", ".html", ".srt", ".vtt"}
DOC_EXT = {".md", ".pdf"}
JUNK = re.compile(r"(^|/)(\.DS_Store|Thumbs\.db|desktop\.ini|\._[^/]*|~\$[^/]*|[^/]*\.(tmp|part|partial|swp|crdownload|pyc))$|(^|/)(__MACOSX|__pycache__|\.ipynb_checkpoints|\.git)/")
INTERNAL_FILE = re.compile(r"internal|provenance|partner_map|renumber", re.I)
INTERNAL_REF = re.compile("|".join(c.INTERNAL_REFS))
EMAIL = re.compile(r"[\w.+-]+@(" + "|".join(re.escape(d) for d in c.INTERNAL_EMAIL_DOMAINS) + r")\b") if c.INTERNAL_EMAIL_DOMAINS else None
ISO6709 = re.compile(r"[+-]\d{1,2}\.\d{3,}[+-]\d{1,3}\.\d{3,}")
MAX_READ = 5 * 1024 * 1024
BIN_EXT = {".parquet", ".mcap", ".bag", ".db3", ".h5", ".hdf5", ".npz", ".npy", ".pkl", ".tsf", ".bin", ".arrow", ".feather"}
MAX_PARQUET = 200 * 1024 * 1024
SCAN_LIMIT, BINARY_LIMIT = 300, 24  # content samples for the name scan: text files below the root, binary data files
TEMPLATE = re.compile(r"[0-9a-f]*[0-9][0-9a-f]*")  # runs with a digit: ids, dates, counters

try:
    import pyarrow.parquet as pq
except ImportError:
    pq = None


class Report:
    def __init__(self):
        self.findings = []

    def add(self, level, check, message, examples=()):
        self.findings.append({"level": level, "check": check, "message": message, "examples": list(examples)[:15]})

    def blocks(self):
        return [f for f in self.findings if f["level"] == "BLOCK"]


def fetch(target, rel, max_bytes=MAX_READ):
    """Bytes of one file (the first `max_bytes`; None for the whole file), or None when unreadable."""
    if target.startswith("s3://"):
        bucket, prefix = c.split_uri(target)
        return s3fast.get(bucket, prefix + rel, max_bytes)
    try:
        with open(Path(target) / rel, "rb") as src:
            return src.read(max_bytes) if max_bytes else src.read()
    except OSError:
        return None


def read_text(target, rel, tmp):
    data = fetch(target, rel)
    if data is None:
        return None
    if rel.lower().endswith(".pdf"):
        dest = Path(tmp) / (str(abs(hash(rel))) + ".pdf")
        dest.write_bytes(data)
        r = c.run(["pdftotext", str(dest), "-"])
        return r.stdout if r.returncode == 0 else None
    return data.decode("utf-8", errors="replace")


def data_file_text(target, rel, size, tmp):
    """Searchable text of a binary data file: parquet column names, metadata and string values when pyarrow is
    available, otherwise the first 5 MB as raw bytes. Returns (text, how)."""
    if rel.lower().endswith(".parquet") and pq and size <= MAX_PARQUET:
        data = fetch(target, rel, None)
        if data is not None:
            dest = Path(tmp) / (str(abs(hash(rel))) + ".parquet")
            dest.write_bytes(data)
            try:
                pf = pq.ParquetFile(dest)
                schema = pf.schema_arrow
                parts = [f.name for f in schema] + [f"{k.decode(errors='replace')}={v.decode(errors='replace')[:20000]}" for k, v in (schema.metadata or {}).items()]
                cols = [f.name for f in schema if str(f.type) in ("string", "large_string")]
                if cols and pf.num_row_groups:
                    table = pf.read_row_group(0, columns=cols)
                    for col in cols:
                        parts += [str(v) for v in table.column(col).unique().to_pylist()[:5000] if v is not None]
                return "\n".join(parts), "parquet"
            except Exception:
                pass
            finally:
                dest.unlink(missing_ok=True)
    data = fetch(target, rel)
    return (data.decode("latin-1") if data is not None else None), "raw"


def scan(text, strong, weak):
    """[(level, kind, matched text)] for one string."""
    hits = []
    if strong:
        hits += [("BLOCK", "partner name", m.group(0)) for m in strong.finditer(text)]
    if weak:
        hits += [("REVIEW", "short partner name", m.group(0)) for m in weak.finditer(text)]
    hits += [("BLOCK", "internal reference", m.group(0)) for m in INTERNAL_REF.finditer(text)]
    hits += [("REVIEW", "internal email", m.group(0)) for m in EMAIL.finditer(text)] if EMAIL else []
    return hits


def sample(items, n):
    if n is None or len(items) <= n:
        return items
    step = len(items) / n
    return [items[int(i * step)] for i in range(n)]


def check_manifest(rep, layout, target, listing, tmp):
    """Reconcile the manifest with the objects. Returns hours from a duration column, when there is one."""
    name = layout.get("manifest")
    sizes = dict(listing)
    if not name:
        rep.add("REVIEW", "manifest", f"layout {layout.get('override_file')} names no manifest; objects were not reconciled against a file list")
        return None
    if name not in sizes:
        return None  # already a BLOCK under required files
    data = fetch(target, name, None)
    if data is None:
        rep.add("BLOCK", "manifest", f"could not read {name}")
        return None
    rows = list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))
    pcol, scol = layout["path_column"], layout["size_column"]
    cols = set(rows[0]) if rows else set()
    if pcol not in cols or scol not in cols:
        rep.add("BLOCK", "manifest", f"{name} needs columns `{pcol}` and `{scol}`; it has {sorted(cols)}")
        return None
    if "sha256" not in cols:
        rep.add("REVIEW", "manifest", f"{name} has no `sha256` column; the customer cannot verify the files they copy")
    listed = Counter(r[pcol] for r in rows)
    dup = [p for p, n in listed.items() if n > 1]
    missing = [p for p in listed if p not in sizes]
    wrong = [f"{r[pcol]} (manifest {r[scol]}, object {sizes[r[pcol]]})" for r in rows if r[pcol] in sizes and str(sizes[r[pcol]]) != str(r[scol]).strip()]
    exempt = {name, *layout["required_files"]}
    unlisted = [p for p in sizes if p not in listed and p not in exempt and not ("/" not in p and Path(p).suffix.lower() in DOC_EXT)]
    if dup:
        rep.add("BLOCK", "manifest", f"{len(dup)} paths appear more than once in {name}", dup)
    if missing:
        rep.add("BLOCK", "manifest", f"{len(missing)} manifest rows have no object in the folder", missing)
    if wrong:
        rep.add("BLOCK", "manifest", f"{len(wrong)} objects differ in size from the manifest", wrong)
    if unlisted:
        rep.add("BLOCK", "manifest", f"{len(unlisted)} objects are not in {name} (root-level .md/.pdf documents are exempt)", unlisted)
    dcol = next((k for k in ("duration_s", "duration_seconds", "duration_sec") if k in cols), None)
    if dcol:
        try:
            return round(sum(float(r[dcol] or 0) for r in rows) / 3600, 2)
        except ValueError:
            rep.add("REVIEW", "manifest", f"`{dcol}` has non-numeric values; hours not computed")
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("target", help="s3://<delivery bucket>/... prefix, or a local directory staged for upload")
    ap.add_argument("--customer", required=True, help="customer folder name, e.g. acme")
    ap.add_argument("--kind", required=True, choices=["sample", "delivery"])
    ap.add_argument("--dest", help="intended s3 uri, required when the target is a local directory")
    ap.add_argument("--scan-all", action="store_true", help=f"read every text file below the root instead of an even sample of {SCAN_LIMIT}")
    ap.add_argument("--partners-file", help="one partner name per line, instead of Atlas")
    ap.add_argument("--sources", help="source map csv (path, source[, partner]) kept outside the delivery: where every file came from. Required; see sources.py")
    ap.add_argument("--spec", help="requirements spec json to check against; only applied when given, never looked up")
    ap.add_argument("--quick", action="store_true", help="listing-based checks only (layout, required files, names, manifest, duplicates): fast, for iterating; no receipt")
    ap.add_argument("--all-files", action="store_true", help=f"open every clip and data file even above {integrity.MEDIA_LIMIT:,} clips / {integrity.OTHER_LIMIT:,} other files (default there: an even sample)")
    ap.add_argument("--full-decode", action="store_true", help="decode every clip end to end instead of its first and last seconds: reads the whole delivery, slow")
    ap.add_argument("--allow-file", action="append", default=[], metavar="GLOB", help="path exempt from the junk / internal-name / zero-byte checks (say why in the report); repeatable")
    ap.add_argument("--allow", action="append", default=[], help="partner name allowed to appear in this delivery (the owner's explicit okay); repeatable")
    args = ap.parse_args()

    rep = Report()
    timing, clock = {}, [time.time()]

    def lap(stage):
        timing[stage] = round(time.time() - clock[0], 1)
        clock[0] = time.time()

    staged = args.target.startswith("s3://")
    uri = args.target if staged else args.dest
    if not uri:
        raise SystemExit("--dest is required for a local directory")
    uri = uri.rstrip("/") + "/"
    bucket, prefix = c.split_uri(uri)
    layout = c.load_layout(args.customer)

    # 1. layout
    if bucket != c.BUCKET:
        rep.add("BLOCK", "layout", f"bucket is `{bucket}`; customer deliveries are staged in `{c.BUCKET}`")
    fields, err = c.parse_path(layout, prefix, args.kind)
    if err:
        rep.add("BLOCK", "layout", err + ("" if layout["standard"] else f" (override {layout['override_file']})"))
        fields = {"customer": args.customer, "kind": args.kind, "dataset": "unparsed", "date": date.today().isoformat()}
    else:
        if fields.get("customer", args.customer) != args.customer:
            rep.add("BLOCK", "layout", f"--customer {args.customer} but the path is under `{fields['customer']}/`")
        if fields["date"] > date.today().isoformat():
            rep.add("REVIEW", "layout", f"date folder {fields['date']} is in the future")
    fields["customer"] = args.customer

    # 2. contents
    listing = c.list_target(args.target)
    lap("list")
    files = [(p, s) for p, s, _ in listing if not p.endswith("/") and p]
    sizes = dict(files)
    if not files:
        rep.add("BLOCK", "contents", "the folder is empty")
    # README.md is required whatever the customer layout says
    for need in dict.fromkeys(["README.md"] + layout["required_files"]):
        if need not in sizes:
            rep.add("BLOCK", "contents", f"required file `{need}` is missing at the delivery root")
    if 0 < sizes.get("README.md", 0) < 300:
        rep.add("REVIEW", "contents", f"README.md is only {sizes['README.md']} bytes; it should describe contents, structure, formats and counts")
    exempt_re = [reqspec.glob_re(g) for g in args.allow_file]
    exempt = lambda p: any(r.match(p) for r in exempt_re)
    empty = [p for p, s in files if s == 0 and not exempt(p)]
    if empty:
        rep.add("BLOCK", "contents", f"{len(empty)} zero-byte files", empty)
    junk = [p for p, _ in files if JUNK.search(p) and not exempt(p)]
    if junk:
        rep.add("BLOCK", "contents", f"{len(junk)} junk or temporary files", junk)
    internal = [p for p, _ in files if INTERNAL_FILE.search(p) and not exempt(p)]
    if internal:
        rep.add("BLOCK", "contents", f"{len(internal)} files look internal (name has internal / provenance / partner_map / renumber); "
                "if a name is legitimate, re-run with --allow-file '<path or glob>'", internal)
    lap("names")

    # 2b. sources: every file traces to where it came from and to a partner (or is declared generated)
    manifest, source_info = None, None
    if not args.sources:
        rep.add("BLOCK", "sources", "no source map: pass --sources <csv> listing where every file came from (path, source[, partner]; "
                "`generated` for files we wrote). Without it the delivery cannot be tied to partners or Atlas assets")
    elif not Path(args.sources).is_file():
        rep.add("BLOCK", "sources", f"source map {args.sources} does not exist")
    elif not staged and Path(args.target).resolve() in Path(args.sources).resolve().parents:
        rep.add("BLOCK", "sources", "the source map is inside the delivery folder; keep it outside, it names partners")
    else:
        rules, errors = sources.load(args.sources)
        if errors:
            rep.add("BLOCK", "sources", f"{len(errors)} rows of the source map cannot be used", errors)
        rows, unmatched, unused = sources.assign(rules, files)
        if unmatched:
            rep.add("BLOCK", "sources", f"{len(unmatched)} files are not covered by the source map", unmatched)
        if unused:
            rep.add("REVIEW", "sources", f"{len(unused)} rows of the source map match no file", unused)
        stamps = {p: m for p, _, m in listing}
        # the Atlas asset lookup reads one row per source path: only on the full check, like the content scans
        manifest, problems, source_info = sources.resolve(rows, sizes, stamps, args.partners_file, lookup_assets=not args.quick)
        for message, examples in problems:
            rep.add("BLOCK", "sources", message, examples)
        if not source_info["assets_looked_up"] and not args.quick:
            rep.add("REVIEW", "sources", "Atlas could not be read from this machine, so asset ids were not looked up; partners come from the map and cached "
                    "locations. Delivered assets will be added to the tracker by whoever applies the record")
        if errors or unmatched or problems:
            manifest = None
    lap("sources")

    with tempfile.TemporaryDirectory() as tmp:
        hours = check_manifest(rep, layout, args.target, files, tmp)
        lap("manifest")

        # 3. partner names and internal references
        names, source, atlas_count = c.partner_names(args.partners_file)
        allow = {a.lower() for a in args.allow}
        names = [n for n in names if n.lower() not in allow]
        if atlas_count == 0:
            rep.add("BLOCK", "partner names", f"no Atlas partner list ({source}); the partner-name scan covered only the alias list. Pass --partners-file (one name per line, e.g. from the Atlas connector).")
        strong, weak = c.name_patterns(names)
        hits = Counter()
        where = {}

        def note(level, kind, text, place):
            hits[(level, kind, text)] += 1
            where.setdefault((level, kind, text), []).append(place)

        # paths: scan each distinct shape once (ids and dates collapsed), not every path
        shapes = {}
        for p, _ in files:
            shapes.setdefault(TEMPLATE.sub("#", p), p)
        for shape, example in shapes.items():
            for level, kind, text in scan(shape, strong, weak):
                note(level, kind + " in a file path", text, example)
        lap("paths")

        texts = [p for p, _ in files if Path(p).suffix.lower() in TEXT_EXT]
        pdfs = [p for p, _ in files if p.lower().endswith(".pdf")]
        chosen, probed, bins_read, integrity_info = [], 0, 0, None
        have_pdftotext = shutil.which("pdftotext") is not None
        if not args.quick:
            root = [p for p in texts if "/" not in p]
            below = [p for p in texts if "/" in p]
            chosen = root + (below if args.scan_all else sample(below, SCAN_LIMIT))
            if have_pdftotext:
                chosen += pdfs
            elif pdfs:
                rep.add("REVIEW", "partner names", f"{len(pdfs)} PDFs were not scanned (no pdftotext on this machine); read them", pdfs)

            unread = []
            with ThreadPoolExecutor(32) as pool:
                for rel, text in pool.map(lambda rel: (rel, read_text(args.target, rel, tmp)), chosen):
                    if text is None:
                        unread.append(rel)
                        continue
                    for level, kind, m in scan(text, strong, weak):
                        note(level, kind, m, rel)
            if unread:
                rep.add("REVIEW", "partner names", f"{len(unread)} files could not be read for the scan", unread)
            cut = [p for p in chosen if sizes[p] > MAX_READ and not p.lower().endswith(".pdf")]
            if cut:
                rep.add("REVIEW", "partner names", f"{len(cut)} text files are larger than 5 MB and were read only that far", cut)
            if len(chosen) < len(texts) + (len(pdfs) if have_pdftotext else 0):
                rep.add("REVIEW", "partner names", f"text scan read {len(chosen)} of {len(texts)} text files (all root files, an even sample below); --scan-all reads every one")
            lap("text")

            # binary data files: a few of each type
            by_ext = {}
            for p, _ in files:
                if Path(p).suffix.lower() in BIN_EXT:
                    by_ext.setdefault(Path(p).suffix.lower(), []).append(p)
            n_bin = sum(map(len, by_ext.values()))
            per = max(1, BINARY_LIMIT // max(1, len(by_ext)))
            picked = [p for group in by_ext.values() for p in sample(group, per)]
            how = Counter()
            with ThreadPoolExecutor(8) as pool:
                for rel, (text, mode) in zip(picked, pool.map(lambda rel: data_file_text(args.target, rel, sizes[rel], tmp), picked)):
                    if text is None:
                        continue
                    bins_read += 1
                    how[mode] += 1
                    for m in (strong.finditer(text) if strong else ()):
                        note("BLOCK", "partner name in a data file", m.group(0), rel)
                    for m in INTERNAL_REF.finditer(text):
                        note("BLOCK", "internal reference in a data file", m.group(0), rel)
            if n_bin:
                rep.add("REVIEW", "partner names", f"searched {bins_read} of {n_bin} binary data files ({how['parquet']} parquet by column names, metadata and string values; "
                        f"{how['raw']} as the first 5 MB of raw bytes, which misses compressed content). Text burned into video frames is not searched: view frames")
            lap("data files")

            # 4. integrity: every clip opens and decodes at both ends, data files are whole; container tags of every clip
            found, tags_by_file, integrity_info = integrity.run_all(args.target, files, args.full_decode, args.all_files)
            for (level, message), paths in sorted(found.items()):
                rep.add(level, "integrity", f"{len(paths)} files: {message}", sorted(paths))
            ii = integrity_info
            if ii["media_checked"] < ii["media_total"] or ii["other_files_checked"] < ii["other_files_total"]:
                rep.add("REVIEW", "integrity", f"large delivery: an even sample was checked ({ii['media_checked']:,} of {ii['media_total']:,} clips, "
                        f"{ii['other_files_checked']:,} of {ii['other_files_total']:,} other files). --all-files checks every one "
                        f"(about {max(1, round(ii['media_total'] * 0.03 / 60))} minutes for the clips)")
            if integrity_info["media_not_checked"]:
                rep.add("REVIEW", "integrity", f"ffprobe is not installed: {integrity_info['media_not_checked']} video and audio files were not opened, "
                        "and container tags were not read")
            probed = len(tags_by_file)
            for rel, tags in tags_by_file.items():
                for k, v in tags.items():
                    if "location" in k.lower() or ISO6709.search(str(v)):
                        note("BLOCK", "location tag in a video container", f"{k}={v}", rel)
                    for level, kind, m in scan(f"{k}={v}", strong, weak):
                        note(level, kind + " in a container tag", m, rel)
            lap("integrity")

        # 4b. byte-identical copies: from the listing, so also on a quick run
        dups = integrity.duplicates(args.target, files)
        if dups is None:
            rep.add("REVIEW", "duplicates", "the listing came without ETags, so identical files were not searched for")
        elif dups:
            rep.add("REVIEW", "duplicates", f"{sum(len(g) - 1 for g in dups)} files are byte-identical copies of another file ({len(dups)} groups); "
                    "say whether that is intended", [" = ".join(g) for g in dups])
        lap("duplicates")

        # 5. customer requirements
        spec_info = None
        if args.spec and not Path(args.spec).exists():
            rep.add("BLOCK", "requirements", f"spec {args.spec} does not exist")
        elif args.spec and args.quick:
            rep.add("REVIEW", "requirements", "--quick skips the requirements spec")
        elif args.spec:
            spec_info = reqspec.apply(Path(args.spec).resolve(), args.target, files, lambda rel: read_text(args.target, rel, tmp), rep.add, tmp)
            lap("requirements")

        for (level, kind, text), n in sorted(hits.items(), key=lambda kv: (kv[0][0], -kv[1])):
            rep.add(level, "partner names" if "partner" in kind else "leaks", f"{kind}: `{text}` x{n}", where[(level, kind, text)])

    total = sum(s for _, s in files)
    receipt = {
        "uri": uri, "staged": staged, "quick": args.quick, **fields,
        "layout": "standard" if layout["standard"] else layout["override_file"],
        "files": len(files), "bytes": total, "hours": hours,
        "listing_sha256": c.listing_hash(listing),
        "partner_list": {"source": source, "names": len(names), "allowed": sorted(args.allow)},
        "allowed_files": args.allow_file,
        "scanned": {"text_files": len(chosen), "text_files_total": len(texts), "pdfs": len(pdfs) if have_pdftotext and not args.quick else 0,
                    "data_files": bins_read, "videos_probed": probed},
        "seconds": timing,
        "requirements": spec_info,
        "integrity": integrity_info and {**integrity_info, "duplicate_files": None if dups is None else sum(len(g) - 1 for g in dups)},
        "sources": source_info,
        "passed": not rep.blocks(),
        "findings": rep.findings,
        "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    # only a full check of the staged folder is a receipt; quick and local runs leave nothing behind
    # the internal manifest (it names partners) goes to the internal bucket, and only for a full check that passed
    manifest_where = manifest_err = None
    if staged and not args.quick and receipt["passed"] and manifest is not None:
        manifest_where, manifest_err = sources.write(c.slug(fields), manifest)
        receipt["internal_manifest"] = {"uploaded": manifest_err is None, "rows": len(manifest)}
    where, err = (c.state_put("receipts", c.slug(fields), receipt) if staged and not args.quick else (None, None))

    print(f"{uri}\n  {len(files):,} files, {total / 2**30:,.2f} GiB" + (f", {hours:,.1f} h" if hours is not None else "") + f"; layout: {receipt['layout']}")
    print(f"  partner list: {len(names)} names from {source}; scanned {len(chosen)}/{len(texts)} text files, {bins_read} data files, {probed} video containers")
    print("  time: " + ", ".join(f"{k} {v}s" for k, v in timing.items()) + f" (total {sum(timing.values()):.0f}s)")
    if source_info:
        print(f"  sources: {source_info['files']:,} files, {source_info['generated']:,} generated, {source_info['partners']} partners, "
              f"{source_info['atlas_assets']:,} Atlas assets" + (" (" + ", ".join(f"{t} {n:,}" for t, n in source_info["atlas_assets_by_tracker"].items()) + ")"
                                                                 if source_info["assets_looked_up"] else " (not looked up)"))
    if integrity_info:
        print(f"  integrity: {integrity_info['media_checked']:,} clips opened" + (", decoded end to end" if args.full_decode else ", start decoded and end read") +
              f"; {integrity_info['other_files_checked']:,} other files checked; {integrity_info['failed']:,} failed")
    if spec_info and spec_info.get("file"):
        print(f"  requirements: {spec_info['file']}: {spec_info['rules']} rules, {spec_info['failed']} failed, {spec_info['not_checked']} not checked, {spec_info['manual_checks']} manual checks")
    for f in rep.findings:
        print(f"  [{f['level']}] {f['check']}: {f['message']}")
        for e in f["examples"][: 15 if " manual: " in f["message"] else 5]:
            print(f"        {e}")
    n_block = len(rep.blocks())
    print(("PASSED" if not n_block else f"FAILED ({n_block} blocking)") + f", {len(rep.findings) - n_block} to review.")
    if args.quick:
        print("Quick run: no content was read and no receipt was written. Run without --quick before recording.")
    elif not staged:
        print("Local check: no receipt. Re-run on the s3 uri after upload.")
    elif err:
        print(f"Receipt NOT uploaded ({err}); kept at {where}. Slug: {c.slug(fields)}")
    else:
        print(f"Receipt: {where}")
    if manifest_where:
        print(f"Internal manifest: {manifest_where}" + (f"  (NOT uploaded: {manifest_err}; send this file to someone who can write there)" if manifest_err else ""))
    sys.exit(1 if n_block else 0)


if __name__ == "__main__":
    main()
