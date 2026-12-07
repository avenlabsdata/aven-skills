"""Write a starting MANIFEST.csv (path, size_bytes[, sha256]) for a local staging directory or an s3 prefix.

    python3 make_manifest.py <local dir | s3://...> [--sha256] [--out MANIFEST.csv]

Paths are relative to the delivery root. `--sha256` hashes local files only (hash before upload). README.md, the
manifest itself and root-level .md/.pdf documents are left out. Add the delivery's own columns (duration_s, clip id,
labels) afterwards; a `duration_s` column lets the tracker record hours.
"""
import argparse
import csv
import hashlib
from pathlib import Path

import common as c


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("target")
    ap.add_argument("--sha256", action="store_true")
    ap.add_argument("--out", default="MANIFEST.csv")
    args = ap.parse_args()
    local = not args.target.startswith("s3://")
    if args.sha256 and not local:
        raise SystemExit("--sha256 needs a local directory")
    rows = [(p, s) for p, s, _ in c.list_target(args.target)
            if p and not p.endswith("/") and p != "MANIFEST.csv" and not ("/" not in p and Path(p).suffix.lower() in (".md", ".pdf"))]
    with open(args.out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["path", "size_bytes"] + (["sha256"] if args.sha256 else []))
        for p, s in rows:
            w.writerow([p, s] + ([sha256(Path(args.target) / p)] if args.sha256 else []))
    print(f"{len(rows):,} rows -> {args.out}")


if __name__ == "__main__":
    main()
