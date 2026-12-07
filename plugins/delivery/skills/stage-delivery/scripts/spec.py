"""Check a delivery against a requirements spec: the machine-readable form of a customer's delivery guide(s).

Specs live in requirements/ and are applied only when the person running the check names one
(`check_delivery.py --spec <file>`); nothing is looked up by customer or dataset. The skill writes a spec
from the customer's documents; every rule carries the clause it came from. Rule types (`"optional": true` lets a rule
pass when nothing matches its glob; `"level": "REVIEW"` downgrades it):

  required        {"paths": ["delivery.json", "calibration/*.json"]}      each path or glob matches at least one file
  allowed_ext     {"extensions": [".mp4", ".json"], "glob": "**"}         no other extension under the glob
  name            {"glob": "**/*.mp4", "regex": "^cam_[a-z_]+\\.mp4$"}    basename (or "full_path": true) matches
  count           {"glob": "episodes/*/episode.json", "min": 1, "max": null, "equals": null}
  dir_contains    {"dirs": "episodes/*", "files": ["episode.json", "videos/*.mp4"]}   every such dir has each
  video           {"glob": "**/*.mp4", "sample": 20, "codec": [...], "width", "height", "min_width", "min_height",
                   "fps": [30], "fps_tolerance": 0.05, "pix_fmt": [...], "audio": false, "min_duration_s",
                   "max_duration_s", "container": [...]}
  json            {"glob": "**/episode.json", "sample": 50,
                   "keys": ["clock.unit", "cameras[].role"],              present (null allowed)
                   "non_null": ["item_id"], "enum": {"clock.domain": ["utc_unix", "gps"]},
                   "regex": {"cameras[].sha256": "^[0-9a-f]{64}$"}, "unique": ["cameras[].camera_id"],
                   "exactly_one_true": ["cameras[].is_primary"], "array_of_objects": ["cameras"],
                   "equal": [["artifacts[role=frames].row_count", "cameras[is_primary=true].frame_count"]],
                   "no_placeholders": true}                               no "", "<...>", TODO/TBD, example-* strings
                  paths: dots, `name[]` = every element, `name[key=value]` = elements where key equals value
  file_index      {"glob": "episodes/*/episode.json", "sample": 50, "lists": ["cameras[]", "artifacts[]", "domain_metadata"],
                   "path_key": "path", "size_key": "size_bytes" (null: none declared), "sha256_key": "sha256",
                   "exclusive": true,                                     every file beside the index is listed in it
                   "verify_sha256": 6, "max_verify_bytes": 2e9,           hash this many listed files (smallest first)
                   "probe": 12, "probe_match": ["width", "height", "codec", "fps", "pix_fmt", "duration_s"],
                   "probe_min": [{"role": "wrist", "min_width": 640, "min_height": 480}, {"role": ".*", ...}],
                   "min_duration_s": 5.06, "min_fps": 5, "fps_multiple": 5,
                   "row_count_key": "row_count"}                          parquet rows equal the declared count
                  an index JSON whose entries name files relative to its own directory, with size and checksum
  parquet_columns {"glob": "episodes/*/frames.parquet", "sample": 20, "columns": ["timestamp_ns"],
                   "types": {"timestamp_ns": "int64"}, "exact": false}    exact: no other columns
  parquet_rows    {"file": "manifest.parquet", "enum": {"record_kind": [...]}, "unique": [["item_id"]],
                   "not_null_when": [{"when": {"record_kind": "item_revision"}, "columns": [...]}],
                   "null_when": [{"when": {...}, "columns": [...]}], "regex": {"metadata_sha256": "^[0-9a-f]{64}$"},
                   "file_refs": {"when": {...}, "path": "metadata_path", "size": "metadata_size_bytes", "sha256": "metadata_sha256",
                                 "sample": 50, "json_match": {"item_id": "item_id"}, "json_len": {"camera_count": "cameras"}},
                   "count_match": {"when": {...}, "glob": "episodes/*/episode.json"}}
  csv_columns     {"file": "MANIFEST.csv", "columns": ["path", "size_bytes"]}
  manual          {"check": "..."} or {"section": "2.3 Cameras", "checks": ["CV-2 ...", "CV-4 ..."]}
                  cannot be mechanized here: the skill verifies each one and reports how

Parquet rules need pyarrow; without it they report REVIEW "not checked" (run the checker with a python that has it).
Violations are BLOCK; manual rules and sampling coverage are REVIEW.
"""
import csv
import hashlib
import io
import json
import re
import shutil
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path

import common as c
import s3fast

try:
    import pyarrow.parquet as pq
except ImportError:  # parquet rules degrade to REVIEW
    pq = None

VIDEO_EXT = {".mp4", ".mov", ".mkv", ".mxf", ".webm", ".avi", ".m4v"}
PLACEHOLDER = re.compile(r"^(|<.*>|TODO|TBD|placeholder|example-.*)$", re.I)


def glob_re(pattern):
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif pattern.startswith("**", i):
            out, i = out + ".*", i + 2
        elif pattern[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif pattern[i] == "?":
            out, i = out + "[^/]", i + 1
        else:
            out, i = out + re.escape(pattern[i]), i + 1
    return re.compile("^" + out + "$")


def sample(items, n):
    if not n or len(items) <= n:
        return list(items)
    step = len(items) / n
    return [items[int(i * step)] for i in range(n)]


def resolve(obj, dotted):
    """Values at a dotted path and how many branches lacked it. `a[]` expands a list, `a[k=v]` filters it."""
    cur, missing = [obj], 0
    for part in dotted.split("."):
        m = re.match(r"^([^\[]+)(?:\[(?:([^=\]]+)=([^\]]*))?\])?$", part)
        key, expand = m.group(1), part.endswith("]")
        nxt = []
        for o in cur:
            if isinstance(o, list) and key.isdigit() and int(key) < len(o):
                v = o[int(key)]
            elif isinstance(o, dict) and key in o:
                v = o[key]
            else:
                missing += 1
                continue
            if not expand:
                nxt.append(v)
            elif not isinstance(v, list):
                missing += 1
            elif m.group(2):
                nxt += [e for e in v if isinstance(e, dict) and json.dumps(e.get(m.group(2))).strip('"') == m.group(3)]
            else:
                nxt += v
        cur = nxt
    return cur, missing


def strings(obj, path=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from strings(v, f"{path}.{k}" if path else k)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from strings(v, f"{path}.{i}")
    elif isinstance(obj, str):
        yield path, obj


def json_problems(rule, obj):
    bad = []
    for k in rule.get("keys", []):
        vals, miss = resolve(obj, k)
        if miss or (not vals and "[" not in k):
            bad.append(f"missing {k}")
    for k in rule.get("non_null", []):
        vals, miss = resolve(obj, k)
        if miss or not vals or any(v is None or v == "" for v in vals):
            bad.append(f"empty {k}")
    for k, allowed in rule.get("enum", {}).items():
        off = [v for v in resolve(obj, k)[0] if v not in allowed]
        if off:
            bad.append(f"{k}={off[0]!r} not in {allowed}")
    for k, pattern in rule.get("regex", {}).items():
        off = [v for v in resolve(obj, k)[0] if v is not None and not re.search(pattern, str(v))]
        if off:
            bad.append(f"{k}={str(off[0])[:40]!r} does not match {pattern}")
    for k in rule.get("unique", []):
        vals = [json.dumps(v) for v in resolve(obj, k)[0]]
        if len(vals) != len(set(vals)):
            bad.append(f"{k} has duplicates")
    for k in rule.get("exactly_one_true", []):
        n = sum(v is True for v in resolve(obj, k)[0])
        if n != 1:
            bad.append(f"{k} is true {n} times (want 1)")
    for k in rule.get("array_of_objects", []):
        vals, miss = resolve(obj, k)
        if miss or not vals or not isinstance(vals[0], list) or not all(isinstance(e, dict) for e in vals[0]):
            bad.append(f"{k} is not an array of objects")
    for a, b in rule.get("equal", []):
        va, vb = resolve(obj, a)[0], resolve(obj, b)[0]
        if va and vb and va[0] != vb[0]:
            bad.append(f"{a}={va[0]} but {b}={vb[0]}")
    if rule.get("no_placeholders"):
        off = [f"{p}={v!r}" for p, v in strings(obj) if PLACEHOLDER.match(v.strip())]
        if off:
            bad.append(f"placeholder or empty values: {off[:3]}")
    return bad


def probe(target, rel):
    if target.startswith("s3://"):
        bucket, prefix = c.split_uri(target)
        url = s3fast.presign(bucket, prefix + rel)
    else:
        url = str(Path(target) / rel)
    r = c.run(["ffprobe", "-v", "error", "-show_entries",
               "format=format_name,duration:stream=codec_type,codec_name,width,height,avg_frame_rate,pix_fmt,nb_frames", "-of", "json", url], timeout=120)
    if r.returncode != 0 or not r.stdout.strip():
        return None
    d = json.loads(r.stdout)
    v = next((s for s in d.get("streams", []) if s.get("codec_type") == "video"), None)
    if v is None:
        return {"no_video": True}
    rate = v.get("avg_frame_rate") or "0/1"
    return {"codec": v.get("codec_name"), "width": v.get("width"), "height": v.get("height"), "pix_fmt": v.get("pix_fmt"),
            "fps": 0.0 if rate.endswith("/0") else float(Fraction(rate)), "duration_s": float(d.get("format", {}).get("duration") or 0),
            "audio": any(s.get("codec_type") == "audio" for s in d.get("streams", [])), "container": d.get("format", {}).get("format_name")}


def video_problems(rule, p):
    if p.get("no_video"):
        return ["no video stream"]
    bad = []
    if "codec" in rule and p["codec"] not in rule["codec"]:
        bad.append(f"codec {p['codec']}")
    for k in ("width", "height"):
        if k in rule and p[k] != rule[k]:
            bad.append(f"{k} {p[k]}")
        if f"min_{k}" in rule and (p[k] or 0) < rule[f"min_{k}"]:
            bad.append(f"{k} {p[k]} < {rule[f'min_{k}']}")
    if "fps" in rule and not any(abs(p["fps"] - f) <= rule.get("fps_tolerance", 0.05) for f in rule["fps"]):
        bad.append(f"fps {p['fps']:.3f}")
    if "min_fps" in rule and p["fps"] < rule["min_fps"]:
        bad.append(f"fps {p['fps']:.2f} < {rule['min_fps']}")
    if "fps_multiple" in rule and p["fps"] and abs(p["fps"] / rule["fps_multiple"] - round(p["fps"] / rule["fps_multiple"])) > 0.01 * p["fps"] / rule["fps_multiple"]:
        bad.append(f"fps {p['fps']:.2f} is not a multiple of {rule['fps_multiple']}")
    if "pix_fmt" in rule and p["pix_fmt"] not in rule["pix_fmt"]:
        bad.append(f"pix_fmt {p['pix_fmt']}")
    if "audio" in rule and p["audio"] != rule["audio"]:
        bad.append("has audio" if p["audio"] else "no audio")
    if "min_duration_s" in rule and p["duration_s"] < rule["min_duration_s"]:
        bad.append(f"duration {p['duration_s']:.2f}s < {rule['min_duration_s']}")
    if "max_duration_s" in rule and p["duration_s"] > rule["max_duration_s"]:
        bad.append(f"duration {p['duration_s']:.1f}s")
    if "container" in rule and p["container"] not in rule["container"]:
        bad.append(f"container {p['container']}")
    return bad


def declared_problems(rule, entry, p):
    """Probe results against what the index entry declares, plus role-based minimums."""
    if p.get("no_video"):
        return ["no video stream"]
    bad = []
    for k in rule.get("probe_match", []):
        want, got = entry.get(k), p.get(k)
        if want is None or got is None:
            continue
        if k in ("fps", "duration_s"):
            if abs(float(want) - got) > max(0.01 * float(want), 0.05):
                bad.append(f"declared {k} {want}, file {got:.3f}")
        elif want != got:
            bad.append(f"declared {k} {want}, file {got}")
    for m in rule.get("probe_min", []):
        if re.search(m["role"], str(entry.get(rule.get("role_key", "role"), ""))):
            for k in ("width", "height"):
                if (p[k] or 0) < m.get(f"min_{k}", 0):
                    bad.append(f"{k} {p[k]} < {m[f'min_{k}']} for role {entry.get('role')}")
            break
    return bad + video_problems({k: rule[k] for k in ("min_duration_s", "min_fps", "fps_multiple") if k in rule}, p)


def matches(row, when):
    return all(row.get(k) == v for k, v in (when or {}).items())


def apply(spec_file, target, files, read_text, add, tmp):
    """Run every rule. `files` is [(rel, size)]; `read_text(rel)` returns text or None; `add(level, check, msg, examples)`."""
    raw = spec_file.read_bytes()
    spec = json.loads(raw)
    sizes = dict(files)
    paths = list(sizes)
    dirs = sorted({"/".join(p.split("/")[:i]) for p in paths for i in range(1, p.count("/") + 1)})
    counts = {"rules": 0, "manual_checks": 0, "failed": 0, "not_checked": 0}
    fetched = {}

    def local(rel):
        """Full local copy of one file (cached)."""
        if not target.startswith("s3://"):
            return Path(target) / rel
        if rel not in fetched:
            bucket, prefix = c.split_uri(target)
            dest = Path(tmp) / f"full_{abs(hash(rel))}{Path(rel).suffix}"
            if sizes.get(rel, 0) > 64 * 1024 * 1024:  # large file: let the CLI do a multipart download
                ok = c.run(["aws", "s3", "cp", "--only-show-errors", target.rstrip("/") + "/" + rel, str(dest)]).returncode == 0
            else:
                data = s3fast.get(bucket, prefix + rel)
                ok = data is not None
                if ok:
                    dest.write_bytes(data)
            fetched[rel] = dest if ok else None
        return fetched[rel]

    def sha256(rel):
        f = local(rel)
        if f is None:
            return None
        h = hashlib.sha256()
        with open(f, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 22), b""):
                h.update(chunk)
        if target.startswith("s3://"):
            f.unlink()
            fetched.pop(rel, None)
        return h.hexdigest()

    texts = {}

    def text_of(rel):
        if rel not in texts:
            texts[rel] = read_text(rel)
        return texts[rel]

    def prefetch(rels):
        """Read a batch in parallel; later rules reuse the same copies."""
        with ThreadPoolExecutor(32) as pool:
            list(pool.map(text_of, [r for r in rels if r not in texts]))

    def load_json(rel):
        try:
            return json.loads(text_of(rel) or "")
        except ValueError:
            return None

    for n, rule in enumerate(spec.get("rules", []), 1):
        rid, kind = rule.get("id", f"R{n}"), rule.get("type")
        level = rule.get("level", "BLOCK")
        clause = f" [{rule['clause']}]" if rule.get("clause") else ""
        counts["rules"] += 1

        def fail(msg, examples=(), lvl=None):
            counts["failed"] += 1
            add(lvl or level, "requirements", f"{rid} {kind}: {msg}{clause}", examples)

        def note(msg, examples=()):
            add("REVIEW", "requirements", f"{rid} {kind}: {msg}{clause}", examples)

        def unchecked(why):
            counts["not_checked"] += 1
            note(f"NOT CHECKED: {why}")

        if "glob" in rule:
            matched = [p for p in paths if glob_re(rule["glob"]).match(p)]
        elif "file" in rule:
            matched = [rule["file"]] if rule["file"] in sizes else []
        else:
            matched = paths
        if kind in ("video", "json", "json_keys", "file_index", "parquet_columns", "parquet_rows", "csv_columns") and not matched:
            if not rule.get("optional"):
                fail(f"no files match {rule.get('glob') or rule.get('file')}")
            continue

        if kind == "manual":
            checks = rule.get("checks") or [rule["check"]]
            counts["manual_checks"] += len(checks)
            head = f"{rule['section']}: " if rule.get("section") else ""
            add("REVIEW", "requirements", f"{rid} manual: {head}{len(checks)} check(s) to verify by hand{clause}" if len(checks) > 1 else f"{rid} manual: {head}{checks[0]}{clause}",
                checks if len(checks) > 1 else ())
        elif kind == "required":
            missing = [g for g in rule["paths"] if not any(glob_re(g).match(p) for p in paths)]
            if missing:
                fail(f"{len(missing)} required paths absent", missing)
        elif kind == "allowed_ext":
            ok = {e.lower() for e in rule["extensions"]}
            bad = [p for p in matched if Path(p).suffix.lower() not in ok]
            if bad:
                fail(f"{len(bad)} files with other extensions ({sorted({Path(p).suffix.lower() for p in bad})})", bad)
        elif kind == "name":
            rx = re.compile(rule["regex"])
            bad = [p for p in matched if not rx.search(p if rule.get("full_path") else p.rsplit("/", 1)[-1])]
            if bad:
                fail(f"{len(bad)} of {len(matched)} names do not match {rule['regex']}", bad)
            elif not matched and not rule.get("optional"):
                fail(f"no files match {rule['glob']}", lvl="REVIEW")
        elif kind == "count":
            n_m = len(matched)
            if ("equals" in rule and rule["equals"] is not None and n_m != rule["equals"]) or n_m < (rule.get("min") or 0) \
                    or (rule.get("max") is not None and n_m > rule["max"]):
                fail(f"{n_m} files match {rule['glob']} (want " + ", ".join(f"{k} {rule[k]}" for k in ("equals", "min", "max") if rule.get(k) is not None) + ")")
        elif kind == "dir_contains":
            targets = [d for d in dirs if glob_re(rule["dirs"]).match(d)]
            bad = []
            for d in targets:
                inside = [p[len(d) + 1:] for p in paths if p.startswith(d + "/")]
                lacks = [f for f in rule["files"] if not any(glob_re(f).match(x) for x in inside)]
                if lacks:
                    bad.append(f"{d}/ lacks {lacks}")
            if not targets:
                if not rule.get("optional"):
                    fail(f"no directories match {rule['dirs']}")
            elif bad:
                fail(f"{len(bad)} of {len(targets)} directories incomplete", bad)
        elif kind == "video":
            if not shutil.which("ffprobe"):
                unchecked("ffprobe is not installed")
                continue
            chosen = sample(matched, rule.get("sample", 20))
            with ThreadPoolExecutor(6) as pool:
                infos = list(pool.map(lambda r: probe(target, r), chosen))
            bad = [f"{p}: " + (", ".join(video_problems(rule, i)) if i else "could not be probed") for p, i in zip(chosen, infos) if not i or video_problems(rule, i)]
            if bad:
                fail(f"{len(bad)} of {len(chosen)} probed videos off spec", bad)
            if len(chosen) < len(matched):
                note(f"probed {len(chosen)} of {len(matched)} files")
        elif kind in ("json", "json_keys"):
            chosen = sample(matched, rule.get("sample", 50))
            prefetch(chosen)
            bad = []
            for p in chosen:
                obj = load_json(p)
                if obj is None:
                    bad.append(f"{p}: not valid JSON (or over the 5 MB read cap)")
                    continue
                probs = json_problems(rule, obj)
                if probs:
                    bad.append(f"{p}: " + "; ".join(probs[:4]))
            if bad:
                fail(f"{len(bad)} of {len(chosen)} JSON files off spec", bad)
            if len(chosen) < len(matched):
                note(f"read {len(chosen)} of {len(matched)} files")
        elif kind == "file_index":
            chosen = sample(matched, rule.get("sample", 50))
            prefetch(chosen)
            pk, hk = rule.get("path_key", "path"), rule.get("sha256_key", "sha256")
            sk = rule["size_key"] if "size_key" in rule else "size_bytes"  # null: the index declares no size
            bad, listed, present = [], [], []  # (rel, entry): size and checksum well-formed / file exists
            for idx in chosen:
                base = idx.rsplit("/", 1)[0] + "/" if "/" in idx else ""
                obj = load_json(idx)
                if obj is None:
                    bad.append(f"{idx}: not valid JSON")
                    continue
                refs = set()
                for lst in rule["lists"]:
                    for e in resolve(obj, lst)[0]:
                        if not isinstance(e, dict) or not e.get(pk):
                            bad.append(f"{idx}: entry in {lst} has no {pk}")
                            continue
                        p = str(e[pk])
                        if p.startswith("/") or ".." in p.split("/") or "://" in p:
                            bad.append(f"{idx}: path {p!r} is not relative to the index")
                            continue
                        rel = base + p
                        refs.add(rel)
                        if rel not in sizes:
                            bad.append(f"{idx}: lists {p}, which is absent")
                            continue
                        present.append((rel, e))
                        if sk and e.get(sk) != sizes[rel]:
                            bad.append(f"{idx}: {p} declared {e.get(sk)} bytes, object is {sizes[rel]}")
                        elif not re.fullmatch(r"[0-9a-f]{64}", str(e.get(hk, ""))):
                            bad.append(f"{idx}: {p} has no valid {hk}")
                        else:
                            listed.append((rel, e))
                if rule.get("exclusive") and base:
                    extra = [p for p in paths if p.startswith(base) and p != idx and p not in refs]
                    bad += [f"{idx}: does not list {p[len(base):]}" for p in extra[:5]]
            # checksums: round-robin over file types (smallest first within a type), within a byte budget
            by_ext = {}
            for item in sorted(listed, key=lambda x: sizes[x[0]]):
                by_ext.setdefault(Path(item[0]).suffix.lower(), []).append(item)
            order = [g[i] for i in range(max(map(len, by_ext.values()), default=0)) for g in by_ext.values() if i < len(g)]
            budget, verified = rule.get("max_verify_bytes", 2e9), 0
            for rel, e in order[: rule.get("verify_sha256", 6) if rule.get("verify_sha256", 6) != "all" else None]:
                if sizes[rel] > budget:
                    continue
                budget -= sizes[rel]
                got = sha256(rel)
                verified += 1
                if got != e.get(hk):
                    bad.append(f"{rel}: declared sha256 {str(e.get(hk))[:12]}..., file hashes to {str(got)[:12]}...")
            # declared media properties
            vids = sample([(r, e) for r, e in present if Path(r).suffix.lower() in VIDEO_EXT], rule.get("probe", 12))
            if vids and shutil.which("ffprobe") and any(k in rule for k in ("probe_match", "probe_min", "min_duration_s", "min_fps", "fps_multiple")):
                with ThreadPoolExecutor(6) as pool:
                    for (rel, e), p in zip(vids, pool.map(lambda x: probe(target, x[0]), vids)):
                        probs = ["could not be probed"] if p is None else declared_problems(rule, e, p)
                        if probs:
                            bad.append(f"{rel}: " + ", ".join(probs))
            rows_checked = 0
            if rule.get("row_count_key") and pq:
                for rel, e in sample([(r, e) for r, e in listed if r.endswith(".parquet") and e.get(rule["row_count_key"]) is not None], 12):
                    f = local(rel)
                    rows = pq.ParquetFile(f).metadata.num_rows if f else None
                    rows_checked += 1
                    if rows != e[rule["row_count_key"]]:
                        bad.append(f"{rel}: declared {rule['row_count_key']} {e[rule['row_count_key']]}, file has {rows} rows")
            if bad:
                fail(f"{len(bad)} problems across {len(chosen)} index files", bad)
            note(f"read {len(chosen)} of {len(matched)} index files; hashed {verified} of {len(listed)} listed files, probed {len(vids)} videos"
                 + (f", counted rows in {rows_checked} parquet files" if rule.get("row_count_key") else ""))
        elif kind == "parquet_columns":
            if not pq:
                unchecked("pyarrow is not available to this python")
                continue
            chosen = sample(matched, rule.get("sample", 20))
            with ThreadPoolExecutor(16) as pool:
                list(pool.map(local, chosen))
            bad = []
            for p in chosen:
                f = local(p)
                try:
                    schema = pq.read_schema(f)
                except Exception as e:  # unreadable parquet is itself a finding
                    bad.append(f"{p}: unreadable ({type(e).__name__})")
                    continue
                have = {fld.name: str(fld.type) for fld in schema}
                probs = [f"missing {col}" for col in rule.get("columns", []) if col not in have]
                probs += [f"{col} is {have[col]}, want {t}" for col, t in rule.get("types", {}).items() if col in have and not have[col].startswith(t)]
                if rule.get("exact"):
                    probs += [f"unexpected column {col}" for col in have if col not in rule.get("columns", [])]
                if probs:
                    bad.append(f"{p}: " + "; ".join(probs[:5]))
            if bad:
                fail(f"{len(bad)} of {len(chosen)} parquet files off spec", bad)
            if len(chosen) < len(matched):
                note(f"read {len(chosen)} of {len(matched)} files")
        elif kind == "parquet_rows":
            if not pq:
                unchecked("pyarrow is not available to this python")
                continue
            try:
                rows = pq.read_table(local(rule["file"])).to_pylist()
            except Exception as e:
                fail(f"{rule['file']} is unreadable ({type(e).__name__})")
                continue
            bad = []
            for col, allowed in rule.get("enum", {}).items():
                off = sorted({str(r.get(col)) for r in rows if r.get(col) not in allowed})
                if off:
                    bad.append(f"{col} has values outside {allowed}: {off[:5]}")
            for col, pattern in rule.get("regex", {}).items():
                off = [r for r in rows if r.get(col) is not None and not re.search(pattern, str(r[col]))]
                if off:
                    bad.append(f"{len(off)} rows: {col} does not match {pattern} (e.g. {str(off[0][col])[:40]!r})")
            for cols in rule.get("unique", []):
                keys = [tuple(str(r.get(k)) for k in cols) for r in rows if all(r.get(k) is not None for k in cols)]
                if len(keys) != len(set(keys)):
                    bad.append(f"{len(keys) - len(set(keys))} duplicate rows on {cols}")
            for cond in rule.get("not_null_when", []):
                for col in cond["columns"]:
                    k = sum(1 for r in rows if matches(r, cond.get("when")) and r.get(col) is None)
                    if k:
                        bad.append(f"{k} rows where {cond.get('when')}: {col} is null")
            for cond in rule.get("null_when", []):
                for col in cond["columns"]:
                    k = sum(1 for r in rows if matches(r, cond.get("when")) and r.get(col) is not None)
                    if k:
                        bad.append(f"{k} rows where {cond.get('when')}: {col} must be null")
            cm = rule.get("count_match")
            if cm:
                want, got = sum(1 for r in rows if matches(r, cm.get("when"))), sum(1 for p in paths if glob_re(cm["glob"]).match(p))
                if want != got:
                    bad.append(f"{want} rows where {cm.get('when')} but {got} files match {cm['glob']}")
            fr = rule.get("file_refs")
            checked = 0
            if fr:
                base = rule["file"].rsplit("/", 1)[0] + "/" if "/" in rule["file"] else ""
                refs = [r for r in rows if matches(r, fr.get("when")) and r.get(fr["path"])]
                for r in refs:
                    rel = base + str(r[fr["path"]])
                    if rel not in sizes:
                        bad.append(f"row {r.get('item_id', '')}: {r[fr['path']]} is absent")
                    elif "size" in fr and r.get(fr["size"]) != sizes[rel]:
                        bad.append(f"row {r.get('item_id', '')}: {r[fr['path']]} declared {r.get(fr['size'])} bytes, object is {sizes[rel]}")
                for r in sample([r for r in refs if base + str(r[fr["path"]]) in sizes], fr.get("sample", 50)):
                    rel = base + str(r[fr["path"]])
                    checked += 1
                    if "sha256" in fr:
                        got = sha256(rel)
                        if got != r.get(fr["sha256"]):
                            bad.append(f"{rel}: manifest sha256 {str(r.get(fr['sha256']))[:12]}..., file hashes to {str(got)[:12]}...")
                    obj = load_json(rel) if (fr.get("json_match") or fr.get("json_len")) else None
                    if obj is not None:
                        for col, jp in fr.get("json_match", {}).items():
                            v = resolve(obj, jp)[0]
                            if not v or (v[0] != r.get(col) and str(v[0]) != str(r.get(col))):
                                bad.append(f"{rel}: {jp}={v[0] if v else None!r} but manifest {col}={r.get(col)!r}")
                        for col, jp in fr.get("json_len", {}).items():
                            v = resolve(obj, jp)[0]
                            if not v or len(v[0]) != r.get(col):
                                bad.append(f"{rel}: {len(v[0]) if v else 0} {jp} but manifest {col}={r.get(col)}")
            if bad:
                fail(f"{len(bad)} problems in {rule['file']} ({len(rows)} rows)", bad)
            if fr:
                note(f"{len(rows)} rows; verified checksum and fields of {checked} referenced files")
        elif kind == "csv_columns":
            text = text_of(rule["file"])
            if text is None:
                fail(f"{rule['file']} is unreadable")
            else:
                header = next(csv.reader(io.StringIO(text.lstrip("﻿"))), [])
                lacks = [col for col in rule["columns"] if col not in header]
                if lacks:
                    fail(f"{rule['file']} lacks columns {lacks}")
        else:
            fail(f"unknown rule type {kind!r}; rule not checked")

    return {"file": str(spec_file.relative_to(c.ROOT)) if spec_file.is_relative_to(c.ROOT) else str(spec_file),
            "sha256": hashlib.sha256(raw).hexdigest(), "source": spec.get("source"), **counts}
