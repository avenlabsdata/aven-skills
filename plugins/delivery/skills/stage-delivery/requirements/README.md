# requirements

Specs available to check a delivery against, named `<customer>__<name>.json`. A spec is the machine-readable form of a
customer's delivery guide or quality spec. **Nothing here is applied by default**: a spec is used only when the person
running the skill names it (`scripts/check_delivery.py --spec requirements/<file>.json`). A spec written during a
session lives in `~/.config/stage-delivery/requirements/` until it is published with the skill.

```json
{
  "source": {"document": "requirements/acme/Delivery_Guide_v2.pdf", "version": "2.0", "received": "2026-12-02"},
  "rules": [
    {"id": "R1", "clause": "§3.1 \"each episode folder contains episode.json and one mp4 per camera\"",
     "type": "dir_contains", "dirs": "episodes/*", "files": ["episode.json", "cam_*.mp4"]},
    {"id": "R2", "clause": "§4 \"H.264, 1920x1080, 30 fps, no audio\"",
     "type": "video", "glob": "**/*.mp4", "sample": 20, "codec": ["h264"], "width": 1920, "height": 1080, "fps": [30], "audio": false},
    {"id": "R3", "clause": "§6 \"faces must be blurred\"", "type": "manual", "check": "Faces are blurred in every camera"}
  ]
}
```

A spec can draw on several documents (a format guide plus a quality spec): list them under `source.documents` with a
short id and prefix each clause with it. Requirements that bind the customer rather than us go under `not_applicable`
with the reason, so the spec accounts for every numbered requirement.

No spec ships with the skill: customer guides are confidential and a spec is only ever used on request. Do not ship
a customer's PDF either; a spec references its documents by name and SHA-256.

Rule types and their fields are listed at the top of `scripts/spec.py`: `required`, `allowed_ext`, `name`, `count`,
`dir_contains`, `video`, `json`, `file_index`, `parquet_columns`, `parquet_rows`, `csv_columns`, `manual`. Parquet rules
need `pyarrow`: run the checker with a python that has it, otherwise they are reported as not checked. Every rule quotes its `clause`. A requirement no rule type
can express is a `manual` rule, never left out. `"level": "REVIEW"` marks a recommendation rather than a requirement.
