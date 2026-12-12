"""Write the starting section of a dataset that is not in the dataset catalog.

    python3 new_dataset.py --name "Dataset name" --data-type video --out dataset.json [--variants "Device 1,Device 2"] [--content-kind open-world]

The output is a `dataset` for the content file, with each standard block and each standard row of the
data type. Each value is "To be confirmed". Replace a value only with a fact from the user or from a
source that the user names. Leave the others as they are: the builder accepts "To be confirmed".

Use it for a new dataset that a person wants to work on in a Google Doc first. When the section is
final, move it to the catalog (see "Move a dataset to the catalog" in SKILL.md).

Data types: the types in `spec-rows.json`, and `other` for a type with no standard rows. `other` gets
four general rows. Add rows that a customer needs to load and check the files.
Standard library only.
"""
import argparse
import json
import sys
from pathlib import Path

import spec_rows

OPEN = "To be confirmed"
OTHER_ROWS = ["Format", "Resolution or size", "Rate", "Units"]  # the general rows of a type with no standard rows


def dataset(name, kind, variants, content_kind=None):
    """Return the starting dataset: the standard blocks, with open values."""
    templates = spec_rows.load()
    labels = OTHER_ROWS if kind == spec_rows.OTHER else [row[0] for row in templates[kind]["rows"]]
    if len(variants) > 1:  # one column for each variant
        specs = {"type": "table", "title": "Technical Specs", "columns": ["Spec"] + variants,
                 "rows": [[label] + [OPEN] * len(variants) for label in labels] + [["Samples", "Available upon request"]]}
    else:
        specs = {"type": "facts", "title": "Technical Specs", "rows": [[label, OPEN] for label in labels] + [["Samples", "Available upon request"]]}
    return {
        "name": name,
        "data_type": kind,
        **({"content_kind": content_kind} if content_kind else {}),
        "description": OPEN,
        "blocks": [
            {"type": "table", "title": "Available Hours", "columns": ["Source", "Hours"], "rows": [["Partner 1", OPEN]]},
            specs,
            {"type": "list", "title": "Available Metadata", "items": [OPEN]},
            {"type": "text", "title": "Availability and Delivery Timing", "paragraphs": ["The delivery time is to be confirmed."]},
        ],
    }


def main():
    kinds = list(spec_rows.load()) + [spec_rows.OTHER]
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--name", required=True, help="name of the dataset, as it shows in the doc")
    ap.add_argument("--data-type", required=True, choices=kinds, help="selects the standard rows of the Technical Specs table")
    ap.add_argument("--content-kind", choices=spec_rows.CONTENT_KINDS,
                    help="open-world (sports, unscripted real-world video) or scripted (cinematic or scripted video). "
                         "Open-world video can leave out the rows Languages and Dubbing")
    ap.add_argument("--variants", default="", help='names of the variants, with commas, for example "Device 1,Device 2". One column for each')
    ap.add_argument("--out", required=True, help="JSON file to write")
    args = ap.parse_args()
    if not args.name.strip():
        sys.exit("ERROR   the name is empty")
    variants = [v.strip() for v in args.variants.split(",") if v.strip()]
    result = dataset(args.name.strip(), args.data_type, variants, args.content_kind)
    Path(args.out).write_text(json.dumps(result, indent=1))
    rows = len(result["blocks"][1]["rows"]) - 1
    print(f"wrote {args.out}: '{result['name']}', data type '{args.data_type}', {rows} Technical Specs row(s), each value open")
    if args.data_type == spec_rows.OTHER:
        print("INFO    the data type has no standard rows. Tell the user. Add the rows that a customer needs.")


if __name__ == "__main__":
    main()
