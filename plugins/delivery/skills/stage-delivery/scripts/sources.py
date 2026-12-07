"""Where each delivered file came from, and the internal manifest built from it.

A delivery is scrubbed of partner names before it is checked, so provenance cannot be recovered from the delivery: the
person staging it passes a source map (`check_delivery.py --sources <csv>`), written when the files are copied. The map
lives outside the delivery (never in the delivery bucket). Columns:

    path      a file relative to the delivery root, a folder ending in `/` (everything below it), or a glob with `*`
    source    `s3://bucket/key` the file was copied or derived from; `s3://bucket/prefix/` (ends in `/`) for a folder or
              glob row copied with the same names; or `generated` for a file we wrote that comes from no partner
    partner   optional Atlas partner name, needed when the source is not under a location registered in Atlas

The most specific row wins: exact path, then glob, then the longest folder; a row with path `*` covers whatever is left.
`README.md` and `MANIFEST.csv` at the root count as generated without a row.

Each file then gets a partner (from the Atlas asset at that exact source path, else the registered location the source
sits under, else the `partner` column) and, when the source is an Atlas asset, its asset id. The result is the internal
manifest, one row per delivered file, written under `manifest_uri` from the private config
(override DELIVERY_MANIFEST_URI) as <slug>.csv.gz. It names partners: it never goes to the delivery bucket.
"""
import csv
import fnmatch
import gzip
import re
import tempfile
from pathlib import Path

import common as c

MANIFEST_URI = c.MANIFEST_URI
GENERATED = "generated"
AUTO_GENERATED = {"README.md", "MANIFEST.csv"}
COLUMNS = ["path", "size_bytes", "modified", "source", "partner_name", "partner_id", "asset_id", "tracker", "resolved_by"]
# Tracker schemas from the private config. Today video and, temporarily, a separate spatial tracker with identical
# delivery tables; earlier entries win a path in both. When the trackers merge, this and record_delivery.py's loop change.
TRACKERS = c.TRACKERS


def load(path):
    """(rules, errors). A rule is {path, source, partner, line, kind} with kind exact | glob | folder."""
    rules, errors = [], []
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        if not {"path", "source"} <= set(reader.fieldnames or []):
            return [], [f"the source map needs `path` and `source` columns (found {reader.fieldnames})"]
        for n, row in enumerate(reader, start=2):
            p, src, partner = (row.get("path") or "").strip().lstrip("/"), (row.get("source") or "").strip(), (row.get("partner") or "").strip()
            if not p and not src:
                continue
            if not p or not (src == GENERATED or re.match(r"^s3://[^/]+/.", src)):
                errors.append(f"line {n}: `{p}` -> `{src}` (source must be an s3:// uri or `{GENERATED}`)")
                continue
            if src.startswith(f"s3://{c.BUCKET}/"):
                errors.append(f"line {n}: the source is the delivery bucket itself; name where the file came from")
                continue
            kind = "folder" if p.endswith("/") or p == "*" else "glob" if "*" in p else "exact"
            p = "" if p == "*" else p  # `*` alone is the catch-all: the least specific row
            rules.append({"path": p, "source": src, "partner": partner, "line": n, "kind": kind,
                          "re": re.compile(fnmatch.translate(p)) if kind == "glob" else None})
    return rules, errors


def assign(rules, files):
    """Match every file to its rule. Returns (rows, unmatched, unused): rows are {path: (source, partner)}."""
    exact = {r["path"]: r for r in rules if r["kind"] == "exact"}
    globs = [r for r in rules if r["kind"] == "glob"]
    folders = sorted((r for r in rules if r["kind"] == "folder"), key=lambda r: -len(r["path"]))
    rows, unmatched, used = {}, [], set()
    for rel, _ in files:
        r = exact.get(rel) or next((g for g in globs if g["re"].match(rel)), None) or next((d for d in folders if rel.startswith(d["path"])), None)
        if r is None:
            if rel in AUTO_GENERATED:
                rows[rel] = (GENERATED, "")
            else:
                unmatched.append(rel)
            continue
        used.add(r["line"])
        src = r["source"]
        if src.endswith("/"):  # copied with the same names: folder rows keep the path below the folder, glob rows the file name
            src += rel[len(r["path"]):] if r["kind"] == "folder" else rel.rsplit("/", 1)[-1]
        rows[rel] = (src, r["partner"])
    unused = [f"line {r['line']}: {r['path'] or '*'}" for r in rules if r["line"] not in used]
    return rows, unmatched, unused


def atlas_partners(partners_file=None):
    """({lower name: (id, name)}, {id: name}, source). Ids are empty when only a names file is available."""
    rows, err = (None, "names file given") if partners_file else c.psql("SELECT id, partner_name FROM general.partners WHERE deleted = false")
    if rows:
        return {r[1].lower(): (r[0], r[1]) for r in rows}, {r[0]: r[1] for r in rows}, "atlas (live)"
    # the names file, else the cached Atlas names; aliases are not partners
    names = c._read_names(Path(partners_file)) if partners_file else c._read_names(c.CACHE / "partner_names.txt")
    return {x.lower(): ("", x) for x in names}, {}, f"names only ({err})"


def atlas_locations():
    """[(bucket, folder prefix, partner id)] registered in Atlas, longest prefix first; cached for machines without a DSN."""
    cache = c.CACHE / "locations.tsv"
    table = c.CFG.get("locations_table")  # registered partner locations, per tracker schema
    if not table:
        return [], "none (no locations_table in the config)"
    rows, err = c.psql(" UNION ".join(f"SELECT bucket_name, coalesce(folder_prefix, ''), partner_id FROM {t}.{table} WHERE partner_id IS NOT NULL"
                                      for t in TRACKERS))
    if rows:
        c.CACHE.mkdir(parents=True, exist_ok=True)
        cache.write_text("\n".join("\t".join(r) for r in rows) + "\n")
    elif cache.exists():
        rows = [line.split("\t") for line in cache.read_text().splitlines() if line]
    else:
        return [], f"none ({err})"
    locs = [(r[0], r[1].strip("/"), r[2]) for r in rows if len(r) == 3]
    return sorted(locs, key=lambda x: -len(x[1])), "atlas" if not err else "cache"


def atlas_assets(paths):
    """{`bucket/key`: (asset id, partner id, tracker)} for the source paths that are Atlas assets; None when Atlas cannot be read."""
    if not c.DSN_FILE.exists():
        return None
    with tempfile.TemporaryDirectory() as tmp:
        src, out = Path(tmp) / "paths.tsv", Path(tmp) / "assets.tsv"
        with open(src, "w", newline="") as f:
            w = csv.writer(f, delimiter="\t", lineterminator="\n", quoting=csv.QUOTE_MINIMAL)
            for p in sorted(paths):
                w.writerow([p])
        sql = (f"CREATE TEMP TABLE _p (p text);\n\\copy _p FROM '{src}' WITH (FORMAT csv, DELIMITER E'\\t')\n"
               "\\copy (" + " UNION ALL ".join(f"SELECT a.s3_file_path, a.id, a.partner_id, '{t}', {n} FROM _p JOIN {t}.assets a ON a.s3_file_path = _p.p "
                                                 f"WHERE a.deleted = false" for n, t in enumerate(TRACKERS)) + " ORDER BY 5) "
               f"TO '{out}' WITH (FORMAT csv, DELIMITER E'\\t')\n")
        _, err = c.psql(sql, timeout=900)
        if err:
            return None
        with open(out, newline="") as f:
            found = {}
            for r in csv.reader(f, delimiter="\t"):
                found.setdefault(r[0], (r[1], r[2], r[3]))
            return found


def resolve(rows, sizes, stamps, partners_file=None, lookup_assets=True):
    """Manifest rows for {path: (source, declared partner)}, plus problems.

    Returns (manifest, problems, info): manifest is a list of COLUMNS-ordered lists, problems a list of
    (message, examples) that must block, info a dict of counts for the receipt (no partner names in it)."""
    by_name, by_id, partner_source = atlas_partners(partners_file)
    locations, location_source = atlas_locations()
    keys = {src[5:] for src, _ in rows.values() if src != GENERATED}
    assets = atlas_assets(keys) if lookup_assets and keys else ({} if not keys else None)

    def location_partner(key):
        bucket, _, rest = key.partition("/")
        for b, prefix, pid in locations:
            if b == bucket and (not prefix or rest == prefix or rest.startswith(prefix + "/")):
                return pid
        return ""

    manifest, unknown, unresolved, mismatch = [], [], [], []
    for rel in sorted(rows):
        src, declared = rows[rel]
        pid = name = asset_id = tracker = ""
        how = GENERATED
        if src != GENERATED:
            key = src[5:]
            if assets and key in assets:
                asset_id, pid, tracker = assets[key]
                how = "asset"
            else:
                pid = location_partner(key)
                how = "location" if pid else ""
            name = by_id.get(pid, "")
            if declared:
                hit = by_name.get(declared.lower())
                if hit is None:
                    unknown.append(f"{rel}: `{declared}`")
                elif pid and hit[0] and hit[0] != pid:
                    mismatch.append(f"{rel}: map says `{declared}`, Atlas says `{name or pid[:8]}` for {src}")
                elif not pid:
                    pid, name, how = hit[0], hit[1], "declared"
                name = name or (hit[1] if hit else "")
            if not (pid or name):
                unresolved.append(f"{rel} <- {src}")
        manifest.append([rel, sizes.get(rel, ""), stamps.get(rel, ""), src, name, pid, asset_id, tracker, how])

    problems = []
    if unknown:
        problems.append((f"{len(unknown)} files name a partner that is not an Atlas partner name (use the exact name in general.partners)", unknown))
    if mismatch:
        problems.append((f"{len(mismatch)} files: the source map's partner disagrees with Atlas", mismatch))
    if unresolved:
        problems.append((f"{len(unresolved)} files have a source with no known partner: the source is not an Atlas asset and not under a registered "
                         "location; add the Atlas partner name in the map's `partner` column", unresolved))
    partners = {r[4] or r[5] for r in manifest if r[-1] != GENERATED}
    info = {"files": len(manifest), "generated": sum(r[-1] == GENERATED for r in manifest), "partners": len(partners - {""}),
            "atlas_assets": len({r[6] for r in manifest if r[6]}), "assets_looked_up": assets is not None,
            "atlas_assets_by_tracker": {t: len({r[6] for r in manifest if r[6] and r[7] == t}) for t in TRACKERS},
            "partner_list": partner_source, "locations": location_source}
    return manifest, problems, info


def write(slug, manifest):
    """Write the manifest locally and upload it. Returns (location, error): on a failed upload it stays in the local cache."""
    local = c.CACHE / "manifests" / f"{slug}.csv.gz"
    local.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(local, "wt", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(COLUMNS)
        w.writerows(manifest)
    uri = f"{MANIFEST_URI}/{slug}.csv.gz"
    r = c.run(["aws", "s3", "cp", "--only-show-errors", str(local), uri])
    if r.returncode != 0:
        return str(local), (r.stderr.strip().splitlines() or ["upload failed"])[-1][:200]
    return uri, None


def read(slug):
    """Manifest rows as dicts, from the internal bucket, else the local cache; None when neither has it."""
    local = c.CACHE / "manifests" / f"{slug}.csv.gz"
    with tempfile.TemporaryDirectory() as tmp:
        got = Path(tmp) / "m.csv.gz"
        r = c.run(["aws", "s3", "cp", "--only-show-errors", f"{MANIFEST_URI}/{slug}.csv.gz", str(got)])
        src = got if r.returncode == 0 and got.exists() else local if local.exists() else None
        if src is None:
            return None
        with gzip.open(src, "rt", newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))
