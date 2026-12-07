"""List what is in the delivery bucket that did not go through the skill.

    python3 audit_bucket.py [--customer acme]

For each customer folder: delivery folders in the standard layout (or the customer's layouts/<customer>.json) with no
tracker record, records still `pending`, delivery folders with no README.md, and folders that fit no layout. Folders
that predate the standard (legacy_prefixes.txt in the private config folder) are skipped. Read-only; exits 1 when anything is reported, so it can run on a schedule.

It only walks where a delivery folder can be: a folder is opened only while it still fits the start of some layout
pattern, so episode and data folders are never listed.
"""
import argparse
import re
import sys

import common as c
import s3fast


def children(prefix):
    out, token = [], None
    while True:
        _, kids, token = s3fast._page(c.BUCKET, prefix, delimiter="/", token=token)
        out += kids
        if not token:
            return out


def segments(pattern):
    """Per-folder regexes of a layout pattern ('^a/(?P<x>..)/b/$' -> ['a', '(?P<x>..)', 'b'])."""
    return [re.compile("^" + seg + "$") for seg in pattern.lstrip("^").rstrip("$").rstrip("/").split("/")]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--customer")
    args = ap.parse_args()
    records = {r["uri"]: r for r in c.state_all("tracker_records").values()}
    legacy_file = c.LOCAL / "legacy_prefixes.txt"
    known_legacy = {l.strip() for l in legacy_file.read_text().splitlines() if l.strip() and not l.startswith("#")} if legacy_file.exists() else set()
    untracked, pending, unfit, no_readme = [], [], [], []

    for cust in ([args.customer + "/"] if args.customer else [ch for ch in children("") if ch != c.STATE_PREFIX]):
        layout = c.load_layout(cust.rstrip("/"))
        patterns = [segments(p) for p in [layout["path_regex"]] + [a["path_regex"] for a in layout.get("alternatives", [])]]
        frontier = [cust]
        while frontier:
            nxt = []
            for folder in frontier:
                parts = folder.rstrip("/").split("/")
                if any(len(parts) == len(p) and all(r.match(x) for r, x in zip(p, parts)) for p in patterns):  # a delivery folder
                    files, _, _ = s3fast._page(c.BUCKET, folder, delimiter="/")
                    if not any(k == folder + "README.md" for k, _, _ in files):
                        no_readme.append(folder)
                    rec = records.get(f"s3://{c.BUCKET}/{folder}")
                    if rec is None:
                        untracked.append(folder)
                    elif rec["status"] != "applied":
                        pending.append(f"{folder}  ({rec['status_detail']})")
                    continue
                for kid in children(folder):
                    top = "/".join(kid.split("/")[:2]) + "/"
                    if top in known_legacy:
                        continue
                    kparts = kid.rstrip("/").split("/")
                    if any(len(kparts) <= len(p) and all(r.match(x) for r, x in zip(p, kparts)) for p in patterns):
                        nxt.append(kid)
                    elif len(kparts) <= 2:  # a new top-level folder that fits no layout
                        unfit.append(kid)
            frontier = nxt

    for title, items in (("No tracker record", untracked), ("Record not applied to Atlas", pending), ("No README.md", no_readme), ("Fits no layout", unfit)):
        print(f"\n{title}: {len(items)}")
        for i in sorted(set(items)):
            print(f"  {i}")
    sys.exit(1 if untracked or pending or unfit or no_readme else 0)


if __name__ == "__main__":
    main()
