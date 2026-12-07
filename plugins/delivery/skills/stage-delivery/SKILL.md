---
name: stage-delivery
description: Stage, check and record a customer delivery or sample set in the customer delivery bucket. Use whenever files are about to be copied into the delivery bucket, a sample set or delivery is being prepared, shared or re-delivered to a customer, or someone asks whether a delivery is ready, complete, free of partner names, or recorded in the Atlas deal tracker. Also use to audit the bucket for deliveries that were never recorded.
---

# Stage a delivery or sample set

## When this skill applies

Use it at three moments, for anything a customer will be given access to in the delivery bucket:

1. **Before upload**: the files are built (locally or in an internal bucket). Decide the path, write the README,
   manifest and source map, check the staging copy, upload.
2. **After upload, before the customer is told**: run the full check on the bucket folder. This is the gate. A pass
   is recorded in the Atlas deal tracker straight away, without being asked (step 5), and an internal manifest of
   every delivered file with its source and partner is saved to the internal manifest location.
3. **When access is granted** (or for a re-delivery): update the tracker row with the delivery date.

It does not build the data, pick clips, or grant access. A person can enter at step 2 alone ("check this folder") or
ask only for the audit.

## What it needs

The scripts ship in this skill's folder. Set `DS` to the skill's base directory (shown when the skill loads) and run
the scripts from there with any `python3` (standard library only).

- The private config folder `~/.config/stage-delivery/` (or `STAGE_DELIVERY_CONFIG_DIR`). It holds `config.json`
  (bucket names, credential paths, internal patterns), `partner_aliases.txt` and `legacy_prefixes.txt`. It is not in
  this repository. If a script says the skill is not set up, stop and tell the owner to get the folder from the skill
  maintainer. Never write its values into a delivery, a commit or a public place. In this file, "the delivery bucket"
  is `delivery_bucket` from `config.json`.
- A shell with the `aws` CLI logged in to an identity that can read the delivery bucket (and write, for staging).
  Check with `aws sts get-caller-identity`. In a session with no shell or no AWS access (a plain chat), say so and stop:
  the checks cannot run there.
- `ffprobe` for video tags; `pyarrow` if parquet files or a requirements spec are involved (without it those checks
  come back as "not checked").
- Partner names come from Atlas. If the check reports "no Atlas partner list", fetch them with the Atlas connector
  (`SELECT partner_name FROM general.partners WHERE deleted = false`), write one name per line to a temporary file, and
  re-run with `--partners-file <file>`. Never store that file in the delivery or the bucket.

## 1. Decide what this is

Settle these before copying anything; ask the owner only for what you cannot work out:

- **Kind**: `sample` (anything sent before a contract or to scope one) or `delivery` (against a signed deal). Ask the
  owner which it is ("Is this a sample set or a delivery against a signed deal?") before copying anything. Skip the
  question only when:
  - they called it a sample ("as a sample", "sample set"): it is a sample;
  - they named the signed deal or contract it is delivered against: it is a delivery;
  - the folder is already staged under `samples/` or `deliveries/`.

  The words "deliver", "delivery", "send", "share" or "ship" on their own settle nothing: people say "deliver this
  set to Acme" about samples. Do not infer the kind from the customer, the content or an existing deal either. A
  wrong kind puts the files in a folder that cannot be deleted and writes the tracker row under the wrong deal.
- **Customer folder**: lower-case, hyphens (`acme-robotics`). Reuse the existing folder name if the customer has one.
- **Dataset**: lower-case snake case naming the content, not the partner (`dashcam_driving`, `ego_kitchen`).
- **Date**: the day the folder is staged, `YYYY-MM-DD`. A re-delivery is a new date folder; never edit a folder the
  customer already has access to.
- **Deal** (deliveries only): the exact Atlas deal name. Samples go under `[samples] <Customer>`.

## 2. Place the files

```
s3://<delivery bucket>/<customer>/samples/<dataset>/<YYYY-MM-DD>/
s3://<delivery bucket>/<customer>/deliveries/<dataset>/<YYYY-MM-DD>/
```

A customer with its own agreed layout has `$DS/layouts/<customer>.json`; the checker applies it automatically. If a
customer asks for a different layout, write `~/.config/stage-delivery/layouts/<customer>.json` (keys in
`$DS/layouts/README.md`, with a `notes` line saying who asked and when) and tell the owner to send it to the skill's
maintainer so it is published for everyone. Inside the date folder the structure is free.

Rules for writing to the bucket:

- Copy server-side (`aws s3 cp` / `sync` from the source bucket). Never use sync's `--delete` option.
- Never delete a whole prefix recursively. Deletes run from an explicit key list checked for zero overlap with the
  manifest, and need the owner's okay.
- Partner identity never appears in a key: use `partner_1/`, `partner_2/` or clip ids. The number-to-name map stays in
  the project that built the delivery, never in this bucket.
- If a write is denied, stop and say so.

### Source map (required, samples and deliveries alike)

The delivery carries no partner names, so where each file came from has to be written down when it is copied. Write
`sources.csv` **outside** the delivery folder (your working directory; never in this bucket) before or while copying:

```
path,source,partner
videos/,s3://<raw bucket>/<partner folder>/batch_3/,
clips/ep01_*.mp4,s3://<raw bucket>/<partner folder>/ep01.mxf,
labels/,s3://some-unregistered-bucket/labels/,Exact Atlas Partner Name
index.json,generated,
```

- `path`: a file, a folder ending in `/`, or a glob. The most specific row wins; `*` alone covers whatever is left.
- `source`: the `s3://` object a file was copied or derived from. A source ending in `/` means "same names below
  here" (what `aws s3 sync` does). A clip or re-encode names the original it was cut from. `generated` is for files
  we wrote that come from no partner; `README.md` and `MANIFEST.csv` need no row.
- `partner`: only when the check says the source has no known partner. Use the exact Atlas partner name; look it up
  with the Atlas connector (`general.partners`, or the registered locations table for a bucket and folder).
- When you run the copy yourself, each `aws s3 cp` / `sync` is one row: write it as you go. When the files arrive
  already built and renamed, ask the person who built them for the mapping; do not guess a source.

## 3. Document it

At the root of the date folder (one README per delivery, not per subfolder):

- `README.md`: what the data is, folder structure, file formats, how files are named, counts and hours, known
  limitations. Written for the customer: no partner names, no internal bucket or tool names, no notes about how we
  reviewed it.
- `MANIFEST.csv`: one row per data file with `path` (relative to the date folder) and `size_bytes`; add `sha256` and
  `duration_s` when available. `python3 $DS/scripts/make_manifest.py <dir or uri> [--sha256]` writes the starting file.

## 4. Check

```bash
python3 $DS/scripts/check_delivery.py s3://<delivery bucket>/<path>/ --customer <customer> --kind sample|delivery --sources <sources.csv>
```

It lists the folder once, checks on every file what the listing can show (layout, `README.md` and other required
files, empty / junk / internal-looking files, manifest against objects, partner names in paths, a source and partner
for every file), and reads a fixed
sample of content (root documents, 300 text files, 24 data files) for partner names and internal references.

It then opens every file (the thorough part, on by default):

- every video and audio clip must open, have a duration, decode at its start and be readable to its end. A clip that
  will not open or is cut off is a `BLOCK`. Container tags of every clip are searched for partner names and locations;
- data files must be whole: parquet, mcap, png, zip, npz, pdf by their start and end markers; json, jsonl and csv by
  parsing;
- byte-identical copies (same size, same checksum) are a `REVIEW`: list them for the owner and ask whether they are
  intended.

Run time follows the number of clips: seconds for a sample set, 4 to 5 minutes per 10,000 clips. Above 20,000 clips
(or 50,000 other files) it checks an even sample and says so; tell the owner, and offer `--all-files`, which opens
every one. Run a check that will take more than a couple of minutes in the background.

Not found by this: damage in the middle of a clip, and the same footage re-encoded or trimmed. `--full-decode`
decodes every clip end to end; it reads the whole delivery, so use it only when the owner asks for it.

- Before upload: the same command on the local staging directory with `--dest <intended uri>`. No receipt.
- `--quick` (listing checks and duplicates only; opens no file, no receipt): while fixing things, or when the owner
  asks for a quick check. Say that clips were not opened. Run the full check once at the end, not after every small
  fix; only the full check can be recorded.

Reading the result:

- `BLOCK`: fix it, then re-run. Do not route around a failure.
- `REVIEW`: look at each one yourself and tell the owner what it was. Short partner names (three or four letters, or one common word) match ordinary
  text; say which hits are real.
- A partner name the owner has explicitly allowed for this customer: `--allow "<name>"`. A file blocked only for its
  name that is legitimate (`internal_imu.json`): `--allow-file '<path or glob>'`. Say either in the report.
- A name that identifies a partner but is not in Atlas (a lab's working name, a rig brand): add it to
  `partner_aliases.txt` in the config folder, re-run, and tell the owner to send it to the skill's maintainer.

A full check of the bucket folder stores a receipt and prints its slug (`<customer>__<kind>__<dataset>__<date>`).
When it passes it also saves the internal manifest (`<slug>.csv.gz`: path, size, source, partner, Atlas asset id) to
the config's `manifest_uri`. That file names partners: never copy it into the delivery bucket, and if
its upload is denied say so and say where the local copy is.

Then do what the script cannot:

- Read `README.md` as the customer would. Do the counts match the manifest? Does anything identify a partner?
- Open a few data files of each type and view frames of a few videos: text burned into frames is not searched.
- Compare against what was promised (the SOW, the sample request). State anything promised that is absent.

### Requirements spec (only when the person asks for it)

Check against a spec only when the person names or links one in their request. Do not apply a spec because one exists
for the customer, and do not go looking for guides.

- They named an existing spec (`$DS/requirements/*.json`): add `--spec <file>` to the check.
- They linked a document with no spec yet: read all of it, write a spec to
  `~/.config/stage-delivery/requirements/<customer>__<name>.json` (rule types in `$DS/requirements/README.md`), one
  rule per requirement with the `clause` it came from; anything the rule types cannot express becomes a `manual` check.
  Show the person the rule list next to the clauses before relying on it: a wrong spec passes a wrong delivery.
- `requirements` findings name the rule and clause. Each `manual` group comes back as `REVIEW`: verify those on real
  files and report how you checked.

## 5. Record it in the Atlas deal tracker

Every time files are staged in the bucket and the full check passes, record it. This is part of staging, not a
separate request: do not ask first and do not wait to be told.

```bash
python3 $DS/scripts/record_delivery.py <slug> --customer-name "<Atlas customer name>" [--deal "<Atlas deal name>"] [--delivered-at YYYY-MM-DD] --recorded-by <owner's Atlas login email> --commit
```

This writes the delivery row and, from the internal manifest, every delivered file that is an Atlas asset (a clip or
re-encode counts as the asset it came from). Files whose source is not an Atlas asset are tracked in the internal
manifest only; report how many.

Atlas currently has two trackers: video, and a separate one for spatial assets (`tracker_schemas` in the config).
The script puts the delivery in whichever holds its assets, and in both when the assets are split, so one delivery can
appear twice, once per tracker, each with its own assets. Report which trackers got a row. When no file is an Atlas
asset the row goes to video; add `--tracker <spatial schema>` for a spatial delivery.

- Take the customer and deal names from Atlas (the script lists the customer's deals when the name does not match). Ask
  the owner only when a delivery could belong to more than one deal. Samples need no deal: they go under
  `[samples] <Customer>`, created if missing.
- Omit `--delivered-at` while the folder is only staged, and re-run with it the day the customer gets access. Re-running
  updates the same row, never adds a second one.
- The script refuses a failed or quick receipt and a folder that changed since the check; fix and re-check, do not
  record by hand.
- Without `--commit` the command is a dry run that writes nothing; use it only when the owner asks to preview.

The write needs a writer credential on the machine (`writer_dsn_file` in the config). Without it the status is
`pending`: the record is stored in the bucket and someone with the credential applies it by running the same command.
Say plainly in the report which of the two happened.

## 6. Report

Report to the owner: the uri, files / size / hours, each REVIEW finding and what it turned out to be, the tracker
row written (deal and delivery name, number of assets) or that it is `pending`, where the internal manifest is and how
many partners it covers (a count, not names, unless the owner asks), and anything not checked. Sharing access with the customer is the owner's step; do not grant access or send
links yourself.

## Auditing

`python3 $DS/scripts/audit_bucket.py [--customer <customer>]` (a few seconds) lists delivery folders with no tracker
record, records still pending, delivery folders with no `README.md`, and new folders that fit no layout.
