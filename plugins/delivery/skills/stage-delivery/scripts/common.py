"""Shared helpers for the delivery staging scripts: paths, layouts, listings, partner names. No boto3: `aws` and `psql` CLIs."""
import hashlib
import json
import os
import re
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LAYOUTS = ROOT / "layouts"
# The skill folder is read-only when it is installed as a plugin, so nothing is written beside the scripts.
CACHE = Path("~/.cache/stage-delivery").expanduser()  # partner-name cache, receipts that could not be uploaded
# Org-specific values (buckets, credentials, names) live in a private config folder, never in this public repo.
LOCAL = Path(os.environ.get("STAGE_DELIVERY_CONFIG_DIR", "~/.config/stage-delivery")).expanduser()
CONFIG_FILE = LOCAL / "config.json"
CONFIG_KEYS = ("delivery_bucket", "state_prefix", "manifest_uri", "read_dsn_file", "writer_dsn_file")


def load_config():
    """Private config.json from the config folder; exits with setup help when it is missing or incomplete."""
    if not CONFIG_FILE.exists():
        raise SystemExit(f"stage-delivery is not set up on this machine: no {CONFIG_FILE}. Ask the skill maintainer "
                         "for the private config folder (see the skill's README).")
    cfg = json.loads(CONFIG_FILE.read_text())
    missing = [k for k in CONFIG_KEYS if k not in cfg]
    if missing:
        raise SystemExit(f"{CONFIG_FILE} lacks {', '.join(missing)}")
    return cfg


CFG = load_config()
BUCKET = CFG["delivery_bucket"]
# Receipts and tracker records live in the bucket, outside every customer folder.
STATE_PREFIX = CFG["state_prefix"].strip("/") + "/"
STATE_URI = os.environ.get("DELIVERY_STATE_URI", f"s3://{BUCKET}/{STATE_PREFIX}").rstrip("/")
DSN_FILE = Path(os.environ.get("DELIVERY_DB_DSN_FILE", CFG["read_dsn_file"])).expanduser()
WRITER_DSN_FILE = Path(os.environ.get("DELIVERY_TRACKER_DSN_FILE", CFG["writer_dsn_file"])).expanduser()
MANIFEST_URI = os.environ.get("DELIVERY_MANIFEST_URI", CFG["manifest_uri"]).rstrip("/")
# Text that must never reach a customer: internal buckets, hosts, paths. Regexes; the delivery bucket is exempt.
INTERNAL_REFS = CFG.get("internal_ref_patterns", []) + [r"/home/[a-z_][a-z0-9_-]*/", r"/Users/[A-Za-z]", r"drive\.google\.com"]
INTERNAL_EMAIL_DOMAINS = CFG.get("internal_email_domains", [])
TRACKERS = tuple(CFG.get("tracker_schemas", ["video"]))

# <customer>/samples|deliveries/<dataset>/<YYYY-MM-DD>/
STANDARD = {
    "path_regex": r"^(?P<customer>[a-z0-9][a-z0-9-]*)/(?P<kind>samples|deliveries)/(?P<dataset>[a-z0-9][a-z0-9_]*)/(?P<date>\d{4}-\d{2}-\d{2})/$",
    "path_help": "<customer>/samples|deliveries/<dataset>/<YYYY-MM-DD>/",
    "date_format": "%Y-%m-%d",
    "required_files": ["README.md", "MANIFEST.csv"],
    "manifest": "MANIFEST.csv",
    "path_column": "path",
    "size_column": "size_bytes",
}
KIND_FOLDER = {"sample": "samples", "delivery": "deliveries"}


def load_layout(customer):
    """Standard layout, overlaid with layouts/<customer>.json when the customer has one (the skill's, else a local one)."""
    layout = dict(STANDARD, standard=True)
    f = next((d / f"{customer}.json" for d in (LAYOUTS, LOCAL / "layouts") if (d / f"{customer}.json").exists()), None)
    if f:
        layout.update(json.loads(f.read_text()), standard=False, override_file=f.name)
    return layout


def split_uri(uri):
    m = re.match(r"^s3://([^/]+)/(.*)$", uri)
    if not m:
        raise SystemExit(f"not an s3 uri: {uri}")
    return m.group(1), m.group(2).rstrip("/") + "/"


def parse_path(layout, prefix, kind):
    """Return (fields, error). `fields` has customer, kind, dataset, date (ISO)."""
    m, used = None, layout
    for alt in [layout] + layout.get("alternatives", []):
        m = re.match(alt["path_regex"], prefix)
        if m:
            used = alt
            break
    if not m:
        helps = [a.get("path_help") or a["path_regex"] for a in [layout] + layout.get("alternatives", [])]
        return None, f"path `{prefix}` does not match the layout " + " or ".join(helps)
    f = {k: v for k, v in m.groupdict().items() if v is not None}
    if "kind" in f:
        f["kind"] = {v: k for k, v in KIND_FOLDER.items()}[f["kind"]]
        if f["kind"] != kind:
            return None, f"--kind {kind} but the path is under `{KIND_FOLDER[f['kind']]}/`"
    else:
        f["kind"] = kind
    try:
        f["date"] = datetime.strptime(f["date"], used.get("date_format", layout["date_format"])).date().isoformat()
    except ValueError:
        return None, f"date `{f['date']}` is not a valid {used.get('date_format', layout['date_format'])} date"
    return f, None


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def _ls(bucket, prefix, recursive):
    """One `aws s3 ls`: ([(key, size, modified)], [child prefixes])."""
    r = run(["aws", "s3", "ls"] + (["--recursive"] if recursive else []) + [f"s3://{bucket}/{prefix}"])
    if r.returncode not in (0, 1) or (r.returncode == 1 and r.stderr.strip()):  # exit 1 with no message: empty prefix
        raise SystemExit(f"listing failed: {r.stderr.strip()[:300]}")
    files, children = [], []
    for line in r.stdout.splitlines():
        if line.lstrip().startswith("PRE "):
            children.append(prefix + line.strip()[4:])
            continue
        parts = line.split(None, 3)
        if len(parts) == 4:
            files.append((parts[3] if recursive else prefix + parts[3], int(parts[2]), f"{parts[0]}T{parts[1]}"))
    return files, children


def list_target(target):
    """[(relative path, size, modified)] for an s3 prefix or a local directory, sorted.

    S3 listing is the slow step on big deliveries (about 3,600 objects/s through the CLI), so it goes through
    s3fast.list_prefix, which lists folders and key ranges in parallel (about 30,000 objects/s)."""
    if not target.startswith("s3://"):
        base = Path(target)
        if not base.is_dir():
            raise SystemExit(f"not a directory: {target}")
        return sorted((str(f.relative_to(base)), f.stat().st_size, str(int(f.stat().st_mtime))) for f in base.rglob("*") if f.is_file())
    bucket, prefix = split_uri(target)
    try:
        import s3fast
        out = s3fast.list_prefix(bucket, prefix)
    except Exception as e:  # direct requests unavailable: one CLI stream, slow but equivalent
        print(f"  (fast listing unavailable: {type(e).__name__}; using the aws CLI)")
        out = [(k, size, stamp.replace("T", " ")) for k, size, stamp in _ls(bucket, prefix, True)[0]]
    return sorted((key[len(prefix):], size, stamp) for key, size, stamp in out if key.startswith(prefix))


def listing_hash(listing):
    """Fingerprint of names, sizes and modification times: any re-upload changes it."""
    h = hashlib.sha256()
    for rel, size, stamp in listing:
        h.update(f"{rel}\t{size}\t{stamp}\n".encode())
    return h.hexdigest()


def state_put(kind, slug_, obj):
    """Store a receipt or tracker record in the bucket. Returns (location, error): on a failed upload the file stays
    in the local cache and the error says why."""
    local = CACHE / kind / f"{slug_}.json"
    local.parent.mkdir(parents=True, exist_ok=True)
    local.write_text(json.dumps(obj, indent=2) + "\n")
    uri = f"{STATE_URI}/{kind}/{slug_}.json"
    r = run(["aws", "s3", "cp", "--only-show-errors", str(local), uri])
    if r.returncode != 0:
        return str(local), (r.stderr.strip().splitlines() or ["upload failed"])[-1][:200]
    return uri, None


def state_get(kind, slug_):
    """(object, where) from the bucket, else from the local cache (a receipt that could not be uploaded), else (None, None)."""
    uri = f"{STATE_URI}/{kind}/{slug_}.json"
    r = run(["aws", "s3", "cp", "--only-show-errors", uri, "-"])
    if r.returncode == 0 and r.stdout.strip():
        return json.loads(r.stdout), uri
    local = CACHE / kind / f"{slug_}.json"
    return (json.loads(local.read_text()), str(local)) if local.exists() else (None, None)


def state_all(kind):
    """Every stored object of one kind (bucket first, local files that were never uploaded added)."""
    out = {}
    with tempfile.TemporaryDirectory() as tmp:
        run(["aws", "s3", "cp", "--only-show-errors", "--recursive", f"{STATE_URI}/{kind}/", tmp])
        for f in list(Path(tmp).glob("*.json")) + list((CACHE / kind).glob("*.json")):
            out.setdefault(f.stem, json.loads(f.read_text()))
    return out


def psql(sql, variables=None, dsn_file=DSN_FILE, timeout=60):
    """Run SQL through psql (tab-separated, no headers). Returns (rows, error)."""
    if not dsn_file.exists():
        return None, f"no DSN file at {dsn_file}"
    cmd = ["psql", dsn_file.read_text().strip(), "-X", "-A", "-t", "-F", "\t", "-v", "ON_ERROR_STOP=1"]
    for k, v in (variables or {}).items():
        cmd += ["-v", f"{k}={v}"]
    try:
        r = subprocess.run(cmd, input=sql, capture_output=True, text=True, timeout=timeout)
    except (FileNotFoundError, subprocess.TimeoutExpired) as e:
        return None, f"psql failed: {type(e).__name__}"
    if r.returncode != 0:
        return None, r.stderr.strip()[:400]
    return [line.split("\t") for line in r.stdout.splitlines() if line], None


def _read_names(f):
    return [s.strip() for s in f.read_text().splitlines() if s.strip() and not s.startswith("#")] if f.exists() else []


def partner_names(partners_file=None):
    """(names, source, Atlas count). Atlas partner names (live, else the cache) plus the private partner aliases."""
    cache = CACHE / "partner_names.txt"
    if partners_file:
        names, source = _read_names(Path(partners_file)), str(partners_file)
    else:
        rows, err = psql("SELECT partner_name FROM general.partners WHERE deleted = false ORDER BY 1")
        if rows:
            names, source = [r[0] for r in rows], "atlas general.partners (live)"
            CACHE.mkdir(parents=True, exist_ok=True)
            cache.write_text("\n".join(names) + "\n")
        elif cache.exists():
            names = _read_names(cache)
            source = f"cache of {datetime.fromtimestamp(cache.stat().st_mtime).date()} ({err})"
        else:
            names, source = [], f"unavailable ({err})"
    atlas_count = len(names)
    names = sorted(set(names + _read_names(LOCAL / "partner_aliases.txt")))
    return names, source, atlas_count


def name_patterns(names):
    """Long names: case-insensitive, any separator between words (blocking). Names of 4 chars or fewer, and
    single all-letter words of 6 or fewer: exact case, whole token (review only: short names and common words collide with
    ordinary text)."""
    strong, weak = [], []
    for n in names:
        if len(n) <= 4 or (n.isalpha() and len(n) <= 6):
            weak.append(n)
        else:
            strong.append(r"[\W_]*".join(re.escape(w) for w in re.split(r"[\W_]+", n) if w))
    edge_l, edge_r = r"(?<![A-Za-z0-9])", r"(?![A-Za-z0-9])"
    s = re.compile(edge_l + "(" + "|".join(sorted(filter(None, strong), key=len, reverse=True)) + ")" + edge_r, re.I) if strong else None
    w = re.compile(edge_l + "(" + "|".join(re.escape(x) for x in sorted(weak, key=len, reverse=True)) + ")" + edge_r) if weak else None
    return s, w


def slug(fields):
    return f"{fields['customer']}__{fields['kind']}__{fields['dataset']}__{fields['date']}" + (f"__{fields['seq']}" if fields.get("seq") else "")
