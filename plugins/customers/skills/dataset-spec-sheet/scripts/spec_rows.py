"""The standard rows of a Technical Specs table for each data type.

`spec-rows.json` holds the rows. `build_doc.py` and `review_doc.py` use this module to compare the
labels of a Technical Specs table with the standard. Standard library only.
"""
import json
import re
from pathlib import Path

ROWS_FILE = Path(__file__).resolve().parent.parent / "spec-rows.json"
OTHER = "other"  # a data type with no standard rows
SAMPLES = "samples"
OPEN_WORLD, SCRIPTED = "open-world", "scripted"  # the content kinds of a dataset
CONTENT_KINDS = (OPEN_WORLD, SCRIPTED)
EXTRA_TABLES = ("breakdown", "technical specs by")  # a block or a catalog section whose title starts with one of these is an extra table


def is_extra_table(title):
    """True for a table that the catalog keeps as its own section: a breakdown table, or Technical Specs by source."""
    return str(title).strip().lower().startswith(EXTRA_TABLES)


def load(path=None):
    return json.loads(Path(path or ROWS_FILE).read_text())


def key(label):
    return re.sub(r"\s+", " ", str(label)).strip().lower()


def optional(data_type, templates, content_kind):
    """Return the keys of the standard rows that a dataset of this content kind can leave out.

    Open-world video (sports, unscripted real-world recordings) can leave out the rows in
    `open_world_optional`, for example Languages and Dubbing. Scripted or cinematic video, and a
    dataset with no content kind, must have each standard row.
    """
    if content_kind != OPEN_WORLD:
        return set()
    return {key(label) for label in templates[data_type].get("open_world_optional", [])}


def check(data_type, labels, templates, content_kind=None):
    """Compare the row labels of a Technical Specs table with the standard rows of the data type.

    Return (problems, extra labels). The standard rows come first, in order and with the exact label.
    Rows that are not in the standard come after them. The Samples row is last.
    """
    can_omit = optional(data_type, templates, content_kind)
    standard = [row[0] for row in templates[data_type]["rows"]]
    labels = [str(label).strip() for label in labels]
    problems = []
    if any(key(label) == SAMPLES for label in labels[:-1]):
        problems.append("the 'Samples' row must be the last row")
    labels = [label for label in labels if key(label) != SAMPLES]
    found = {key(label): label for label in labels}
    for want in standard:
        if key(want) not in found:
            if key(want) in can_omit:
                continue
            problems.append(f"the standard row '{want}' is missing. Write 'To be confirmed' or 'Not applicable' for the value")
        elif found[key(want)] != want:
            problems.append(f"write the label '{found[key(want)]}' as '{want}'")
    known = {key(label) for label in standard}
    present = [key(label) for label in labels if key(label) in known]
    if present != [key(label) for label in standard if key(label) in found]:
        problems.append(f"the standard rows are not in the standard order: {', '.join(standard)}")
    extras = [label for label in labels if key(label) not in known]
    last = max((i for i, label in enumerate(labels) if key(label) in known), default=-1)
    early = [label for label in labels[:last] if key(label) not in known]
    if early:
        problems.append(f"put the rows that are not in the standard after the standard rows: {', '.join(early)}")
    return problems, extras


def best_type(labels, templates):
    """Return the data type whose standard rows fit the labels best, or None when no type fits half of its rows."""
    have = {key(label) for label in labels}
    found = lambda name: len(have & {key(row[0]) for row in templates[name]["rows"]})
    share = lambda name: found(name) / len(templates[name]["rows"])
    # Two types can fit in full: `multicam-video` has each row of `video`. Then the type with more rows is the better fit.
    name = max(templates, key=lambda name: (share(name), found(name)))
    return name if share(name) >= 0.5 else None
