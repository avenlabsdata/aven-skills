"""Record a checked delivery or sample set in the Atlas Deals module (general.deals -> video.deliveries).

    python3 record_delivery.py <slug> --customer-name "Acme" [--deal "Acme SOW 1"]
                               [--delivered-at 2026-12-02] [--note "..."] [--commit]

Samples go under the deal `[samples] <Customer>` (created on first use); a regular delivery needs --deal, the exact name
of an existing Atlas deal. One row per delivery folder, named `<dataset>_<date>`, upserted on (deal, name). `<slug>` is
what check_delivery.py printed; the receipt is read from the bucket's receipts folder. Requires a passing full receipt
whose listing still matches the bucket. Always stores a tracker record next to the receipts; the database write is a dry
run (ROLLBACK) unless --commit, and is skipped with status `pending` when the role in the DSN file cannot write to the
Deals module tables.

Delivered assets: every file in the internal manifest (sources.py) that is an Atlas asset is added to the delivery as
delivery_folders (one per top-level directory) + delivery_asset_memberships, in the same transaction. Temporarily
Atlas has two trackers, video and spatial: the delivery gets a row in each tracker that
holds some of its assets, with that tracker's assets under it. See sources.TRACKERS for what changes when they merge.
Files derived from an asset (clips, re-encodes) count as that asset. Rows are only added, never removed.
"""
import argparse
import csv
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import common as c
import sources

# Writer credential from the private config (or DELIVERY_TRACKER_DSN_FILE), else the read DSN (then `pending`).
TRACKER_DSN = c.WRITER_DSN_FILE if c.WRITER_DSN_FILE.exists() else c.DSN_FILE

# One delivery row per tracker (sources.TRACKERS: video and, temporarily, a separate spatial tracker).
# `__T__` is the tracker's schema; the deal is shared (general.deals).
DEAL_SQL = r"""
BEGIN;
INSERT INTO general.deals (customer_id, deal_name, deleted)
SELECT :'customer_id'::uuid, :'deal', false
WHERE NOT EXISTS (SELECT 1 FROM general.deals WHERE customer_id = :'customer_id'::uuid AND deal_name = :'deal' AND deleted = false);
SELECT id AS deal_id FROM general.deals WHERE customer_id = :'customer_id'::uuid AND deal_name = :'deal' AND deleted = false LIMIT 1 \gset
"""
DELIVERY_SQL = r"""
UPDATE __T__.deliveries
SET delivery_description = :'description', delivered = (:'delivered_at' <> ''), delivered_at = NULLIF(:'delivered_at', '')::timestamp, updated_at = now()
WHERE deal_id = :'deal_id'::uuid AND delivery_name = :'delivery' AND deleted = false;
INSERT INTO __T__.deliveries (deal_id, delivery_name, delivery_description, delivered, delivered_at, deleted)
SELECT :'deal_id'::uuid, :'delivery', :'description', (:'delivered_at' <> ''), NULLIF(:'delivered_at', '')::timestamp, false
WHERE NOT EXISTS (SELECT 1 FROM __T__.deliveries WHERE deal_id = :'deal_id'::uuid AND delivery_name = :'delivery' AND deleted = false);
SELECT 'row', '__T__', d.id, g.deal_name, d.delivery_name, d.delivered, d.delivered_at FROM __T__.deliveries d JOIN general.deals g ON g.id = d.deal_id
WHERE d.deal_id = :'deal_id'::uuid AND d.delivery_name = :'delivery' AND d.deleted = false;
"""

# Delivered assets, the way Atlas already models them: delivery -> delivery_folders -> delivery_asset_memberships.
# One folder per top-level directory of the delivery; rows already there are left alone, nothing is removed.
ASSETS_SQL = r"""
SELECT id AS delivery_id FROM __T__.deliveries WHERE deal_id = :'deal_id'::uuid AND delivery_name = :'delivery' AND deleted = false LIMIT 1 \gset
CREATE TEMP TABLE _m___T__ (folder text, asset_id text) ON COMMIT DROP;
\copy _m___T__ FROM '__PAIRS__' WITH (FORMAT csv, DELIMITER E'\t')
INSERT INTO __T__.delivery_folders (delivery_id, folder_name, parent_id, created_by_user_id)
SELECT :'delivery_id'::uuid, f.folder, NULL, :'user_id'::uuid FROM (SELECT DISTINCT folder FROM _m___T__) f
WHERE NOT EXISTS (SELECT 1 FROM __T__.delivery_folders x WHERE x.delivery_id = :'delivery_id'::uuid AND x.folder_name = f.folder AND x.parent_id IS NULL);
INSERT INTO __T__.delivery_asset_memberships (asset_id, delivery_folder_id)
SELECT DISTINCT m.asset_id, x.id FROM _m___T__ m
JOIN __T__.delivery_folders x ON x.delivery_id = :'delivery_id'::uuid AND x.folder_name = m.folder AND x.parent_id IS NULL
JOIN __T__.assets a ON a.id = m.asset_id
ON CONFLICT (delivery_folder_id, asset_id) DO NOTHING;
SELECT 'assets', '__T__', count(DISTINCT x.id), count(m.id) FROM __T__.delivery_folders x
LEFT JOIN __T__.delivery_asset_memberships m ON m.delivery_folder_id = x.id WHERE x.delivery_id = :'delivery_id'::uuid;
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("slug", help="receipt slug printed by check_delivery.py (<customer>__<kind>__<dataset>__<date>)")
    ap.add_argument("--customer-name", required=True, help="customer name exactly as in Atlas (general.customers), e.g. \"Acme Robotics\"")
    ap.add_argument("--deal", help="exact Atlas deal name; required for a regular delivery, optional for a sample ([samples] <deal> instead of [samples] <Customer>)")
    ap.add_argument("--delivered-at", default="", help="YYYY-MM-DD the customer was given access; omit while it is only staged")
    ap.add_argument("--note", default="")
    ap.add_argument("--tracker", choices=sources.TRACKERS, help="tracker for the delivery row when no file is an Atlas asset (default video; "
                    "the second schema is the spatial tracker). With Atlas assets the row goes wherever the assets are, in both if they are split")
    ap.add_argument("--recorded-by", default=os.environ.get("DELIVERY_USER_EMAIL", ""), help="your Atlas login email (or DELIVERY_USER_EMAIL): "
                    "Atlas requires a user on the delivery folders that hold the delivered assets")
    ap.add_argument("--commit", action="store_true", help="COMMIT instead of ROLLBACK")
    args = ap.parse_args()

    slug = Path(args.slug).stem  # a path or uri to the receipt works too
    r, source = c.state_get("receipts", slug)
    if r is None:
        raise SystemExit(f"no receipt named {slug}; run check_delivery.py on the s3 uri first")
    if not source.startswith("s3://"):
        print(f"note: this receipt was never uploaded to the bucket (read from {source})")
    if not r.get("staged") or r.get("quick"):
        raise SystemExit("this receipt is not a full check of the staged folder; run check_delivery.py on the s3 uri without --quick")
    if not r["passed"]:
        raise SystemExit("the receipt did not pass; fix the blocking findings and re-run check_delivery.py")
    if c.listing_hash(c.list_target(r["uri"])) != r["listing_sha256"]:
        raise SystemExit("the folder changed since it was checked; re-run check_delivery.py")
    if args.delivered_at:
        datetime.strptime(args.delivered_at, "%Y-%m-%d")

    sample = r["kind"] == "sample"
    if not sample and not args.deal:
        raise SystemExit("--deal is required for a regular delivery")
    deal = f"[samples] {args.deal or args.customer_name}" if sample else args.deal
    size = f"{r['bytes'] / 2**40:,.2f} TiB" if r["bytes"] >= 2**40 else f"{r['bytes'] / 2**30:,.2f} GiB"
    description = "; ".join(filter(None, [
        f"{'Sample set' if sample else 'Delivery'} staged at {r['uri']}",
        f"{r['files']:,} files, {size}" + (f", {r['hours']:,.1f} h" if r.get("hours") is not None else ""),
        f"checked {r['checked_at'][:10]} (listing {r['listing_sha256'][:12]})",
        args.note,
    ]))
    record = {
        "slug": c.slug(r), "kind": r["kind"], "customer": args.customer_name, "deal": deal,
        "delivery_name": f"{r['dataset']}_{r['date']}", "description": description,
        "delivered_at": args.delivered_at or None, "uri": r["uri"], "listing_sha256": r["listing_sha256"],
        "status": "pending", "status_detail": "", "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }

    # delivered assets: (top-level folder, Atlas asset id) pairs per tracker, from the internal manifest
    manifest = sources.read(record["slug"])
    if manifest is None:
        raise SystemExit("no internal manifest for this receipt; re-run check_delivery.py with --sources")
    if not (r.get("sources") or {}).get("assets_looked_up") and c.DSN_FILE.exists():  # checked on a machine that could not read Atlas
        found = sources.atlas_assets({m["source"][5:] for m in manifest if m["source"].startswith("s3://")})
        if found is not None:
            for m in manifest:
                hit = found.get(m["source"][5:]) if m["source"].startswith("s3://") else None
                if hit:
                    m["asset_id"], m["partner_id"], m["tracker"], m["resolved_by"] = hit[0], hit[1], hit[2], "asset"
            sources.write(record["slug"], [[m[k] for k in sources.COLUMNS] for m in manifest])
    pairs = {}
    for m in manifest:
        if m["asset_id"]:
            pairs.setdefault(m.get("tracker") or "video", set()).add((m["path"].split("/", 1)[0] if "/" in m["path"] else r["dataset"], m["asset_id"]))
    # a delivery row goes in every tracker that holds some of its assets; with no Atlas assets, in --tracker (default video)
    trackers = [t for t in sources.TRACKERS if t in pairs or t == args.tracker] or ["video"]
    record.update(manifest_files=len(manifest), trackers=trackers, atlas_assets={t: len({a for _, a in pairs.get(t, ())}) for t in trackers},
                  assets_status={t: "none in this delivery" if t not in pairs else "pending" for t in trackers})

    def finish(status, detail, code=0):
        record.update(status=status, status_detail=detail)
        where, err = c.state_put("tracker_records", record["slug"], record)
        print(f"deal:     {deal}\ndelivery: {record['delivery_name']}\n          {description}")
        for t in record["trackers"]:
            print(f"assets ({t}): {record['atlas_assets'][t]:,} Atlas assets among {record['manifest_files']:,} files: {record['assets_status'][t]}")
        print(f"status:   {status}" + (f" ({detail})" if detail else "") + f"\nrecord:   {where}" + (f"  (NOT uploaded: {err})" if err else ""))
        sys.exit(code)

    rows, err = c.psql("SELECT id FROM general.customers WHERE customer_name = :'n' AND deleted = false", {"n": args.customer_name}, TRACKER_DSN)
    if err:
        finish("pending", f"database not reachable: {err}")
    if not rows:
        finish("pending", f"no Atlas customer named {args.customer_name!r}; add the customer in Atlas or fix --customer-name", 1)
    customer_id = rows[0][0]
    rows, _ = c.psql("SELECT 1 FROM general.deals WHERE customer_id = :'c'::uuid AND deal_name = :'d' AND deleted = false", {"c": customer_id, "d": deal}, TRACKER_DSN)
    if not rows and not sample:
        names, _ = c.psql("SELECT deal_name FROM general.deals WHERE customer_id = :'c'::uuid AND deleted = false ORDER BY 1", {"c": customer_id}, TRACKER_DSN)
        finish("pending", f"no deal named {deal!r} for {args.customer_name}; existing: {[n[0] for n in names or []]}", 1)
    tables = ["general.deals"] + [f"{t}.deliveries" for t in trackers] + [f"{t}.{x}" for t in pairs for x in ("delivery_folders", "delivery_asset_memberships")]
    rows, _ = c.psql("SELECT " + " AND ".join(f"has_table_privilege(current_user, '{t}', 'INSERT')" for t in tables)
                     + " AND " + " AND ".join(f"has_table_privilege(current_user, '{t}.deliveries', 'UPDATE')" for t in trackers) + ", current_user", None, TRACKER_DSN)
    if not rows or rows[0][0] != "t":
        finish("pending", f"role {rows[0][1] if rows else '?'} cannot write {', '.join(tables)}; apply this record from a role that can")

    variables = {"customer_id": customer_id, "deal": deal, "delivery": record["delivery_name"], "description": description, "delivered_at": args.delivered_at}
    user = None
    if pairs:
        user, _ = c.psql("SELECT id FROM general.users WHERE lower(email) = lower(:'e') LIMIT 1", {"e": args.recorded_by}, TRACKER_DSN) if args.recorded_by else (None, None)
        if user:
            variables.update(user_id=user[0][0])
    sql, tmps = DEAL_SQL, []
    for t in trackers:
        sql += DELIVERY_SQL.replace("__T__", t)
        if t in pairs and not user:
            record["assets_status"][t] = "not written: pass --recorded-by <your Atlas login email> (no Atlas user for " + repr(args.recorded_by) + ")"
        elif t in pairs:
            tmp = tempfile.NamedTemporaryFile("w", suffix=".tsv", delete=False, newline="")
            csv.writer(tmp, delimiter="\t", lineterminator="\n").writerows(sorted(pairs[t]))
            tmp.close()
            tmps.append(tmp.name)
            sql += ASSETS_SQL.replace("__T__", t).replace("__PAIRS__", tmp.name)  # \copy takes no psql variables
    out, err = c.psql(sql + ("COMMIT;" if args.commit else "ROLLBACK;"), variables, TRACKER_DSN, timeout=1800)
    for name in tmps:
        os.unlink(name)
    if err:
        finish("pending", f"write failed: {err}", 1)
    written = [x for x in out if len(x) == 7 and x[0] == "row"]  # row, tracker, id, deal, delivery, delivered, delivered_at
    if len(written) != len(trackers):
        finish("pending", "the write returned no delivery row", 1)
    for x in out:
        if len(x) == 4 and x[0] == "assets":
            record["assets_status"][x[1]] = f"{x[3]} asset rows in {x[2]} folders" + ("" if args.commit else " (rolled back)")
    for x in written:
        print(f"row ({x[1]}):", " | ".join(x[2:]), "(rolled back)" if not args.commit else "")
    finish("applied" if args.commit else "pending", "" if args.commit else "dry run rolled back; re-run with --commit")


if __name__ == "__main__":
    main()
