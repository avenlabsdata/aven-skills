# stage-delivery

Maintainer notes for the `stage-delivery` skill. `SKILL.md` is the procedure Claude follows. This file is for the
people who change it.

The skill stages sample sets and customer deliveries in the delivery bucket. It checks them before a customer gets
access, and it records each one in the Atlas deal tracker.

## Setup on a machine

1. Install the `aven-delivery` plugin (repo README).
2. Get the private config folder from the skill maintainer. Put it at `~/.config/stage-delivery/`, or point
   `STAGE_DELIVERY_CONFIG_DIR` at it.
3. Make sure the machine has the `aws` CLI (logged in) and `ffprobe`. Optional: `pyarrow` (parquet contents and spec
   rules), `pdftotext` (PDFs), `psql` and the database credential files the config names.

Without the config folder every script stops and says that the skill is not set up.

## The private config folder

This repository is public. Bucket names, credential paths, partner names and customer names never go in it. They live
in the config folder:

| File | What |
|---|---|
| `config.json` | Keys below. `config.example.json` shows the shape with placeholder values. |
| `partner_aliases.txt` | Names that identify a partner but are not Atlas partner names. One per line. |
| `legacy_prefixes.txt` | Customer folders that predate the layout standard. The audit skips them. |
| `layouts/<customer>.json` | Optional customer layouts (keys in `layouts/README.md`). |
| `requirements/*.json` | Optional customer specs (rule types in `requirements/README.md`). |

`config.json` keys:

| Key | Required | What |
|---|---|---|
| `delivery_bucket` | yes | Bucket that customers get access to. |
| `state_prefix` | yes | Prefix in that bucket for receipts and tracker records. Keep it outside every customer access grant: receipts name partner hits. |
| `manifest_uri` | yes | Internal `s3://` prefix for the internal manifests. They name partners. |
| `read_dsn_file` | yes | File with a read DSN for Atlas. Without it partner names come from the cache. |
| `writer_dsn_file` | yes | File with a DSN that can write the Deals tables. Without it records stay `pending`. |
| `tracker_schemas` | no | Schemas that hold delivery tables, first wins. Default `["video"]`. |
| `locations_table` | no | Table of registered partner locations in each tracker schema. |
| `internal_email_domains` | no | Email domains that must not reach a customer. |
| `internal_ref_patterns` | no | Regexes for internal buckets and hosts. Exempt the delivery bucket with a negative lookahead. |

Environment overrides: `DELIVERY_STATE_URI`, `DELIVERY_MANIFEST_URI`, `DELIVERY_DB_DSN_FILE`,
`DELIVERY_TRACKER_DSN_FILE`, `DELIVERY_USER_EMAIL`, `AWS_REGION`.

## Where state lives

- Receipts and tracker records: `s3://<delivery_bucket>/<state_prefix>/{receipts,tracker_records}/<slug>.json`.
- Internal manifests: `<manifest_uri>/<slug>.csv.gz`.
- On a machine: `~/.cache/stage-delivery/` (partner-name cache, receipts whose upload was denied).
- Nothing is written to the skill folder.

## Scripts

| Script | What |
|---|---|
| `make_manifest.py` | Starting `MANIFEST.csv` for a directory or prefix. |
| `check_delivery.py` | The check: layout, required files, junk and internal files, manifest against objects, partner names and internal references, source map, file integrity. Stores a receipt. |
| `integrity.py` | Opens every clip and data file. Lists byte-identical files. |
| `spec.py` | Opt-in check against a customer spec (`--spec`). |
| `sources.py` | Source map and internal manifest. |
| `record_delivery.py` | Writes the tracker row and the delivered assets from a passing receipt. |
| `audit_bucket.py` | Folders with no record, records not applied, no `README.md`, folders that fit no layout. |
| `s3fast.py`, `common.py` | Fast read-only S3 access and shared helpers. |

## Tests

    python3 tests/stage-delivery/run_tests.py

Run from the repo root, with a python that has `pyarrow` for the spec cases. The tests use local fixtures, a
throwaway config folder and invented names. They need `ffmpeg` and `ffprobe`. They read no bucket and no database.

## Landmines

- Short partner names (four characters or fewer, or one word of six letters or fewer) match ordinary text. They are
  exact-case and only `REVIEW`. A partner named like a common word matched that word in ordinary task text.
- Never delete in the bucket by prefix. Deletes run from an explicit key list, checked against the manifest. A
  past deletion incident set this rule.
- The trackers for video and spatial assets are split today. When they merge, change `tracker_schemas` and the
  per-tracker loop in `record_delivery.py`, and decide what to do with deliveries recorded twice.
