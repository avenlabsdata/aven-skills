"""Tests for the dataset-spec-sheet builder. Local files only: no network, no Drive.

    python3 tests/dataset-spec-sheet/run_tests.py
"""
import copy
import json
import subprocess
import sys
import tempfile
from pathlib import Path

SKILL = Path(__file__).resolve().parents[2] / "plugins/customers/skills/dataset-spec-sheet"
BUILD = [sys.executable, str(SKILL / "scripts/build_doc.py")]
EXAMPLE = json.loads((SKILL / "references/example-content.json").read_text())
TMP = Path(tempfile.mkdtemp())
fails = []


def build(content, *more):
    """Run the builder on a content dict. Return (exit code, stdout, html or '')."""
    src, out = TMP / "content.json", TMP / "sheet.html"
    src.write_text(json.dumps(content))
    out.unlink(missing_ok=True)
    r = subprocess.run(BUILD + [str(src), "--out", str(out), "--no-logo-check", *more], capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr, out.read_text() if out.exists() else ""


def expect(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name)
    if not ok:
        fails.append(name)
        print("     " + detail[:400])


def edited(change):
    content = copy.deepcopy(EXAMPLE)
    change(content)
    return content


# the example builds, with every dataset, the brand and the logo
code, log, page = build(EXAMPLE)
brand = json.loads((SKILL / "brand.json").read_text())
expect("example builds", code == 0 and page, log)
expect("title and customer line", "Aven Labs Dataset Spec Sheet</h1>" in page and "Prepared for Customer A, December 2026" in page)
expect("datasets are numbered", "<h2>1. Multicam studio video</h2>" in page and "<h2>2. Handheld gripper manipulation</h2>" in page)
expect("logo and brand colors", brand["logo_url"] in page and brand["table_header_fill"] in page)
expect("facts label cell", '<td class="k">Frame rate</td><td>25 fps, constant</td>' in page)
expect("markdown link", '<a href="https://samples.example.com/multicam-studio/">Sample viewer</a>' in page)
expect("samples row spans the device columns", '<tr><td>Samples</td><td colspan="2">Available upon request</td></tr>' in page)
expect("nested list", "<li>On request:<ul><li>Face blurring</li>" in page)

# one dataset: no number in the heading
code, log, page = build(edited(lambda c: (c["datasets"].pop(), c.pop("summary"))))
expect("single dataset has no number", code == 0 and "<h2>Multicam studio video</h2>" in page, log)

# text is escaped
code, log, page = build(edited(lambda c: c["datasets"][0].update(description="Rates < 30 fps & **bold** text")))
expect("html is escaped, bold works", "Rates &lt; 30 fps &amp; <b>bold</b> text" in page, log)

# content problems stop the build
BAD = {
    "empty value": lambda c: c["datasets"][0]["blocks"][1]["rows"].__setitem__(0, ["Format", " "]),
    "placeholder TBD": lambda c: c["datasets"][0]["blocks"][1]["rows"].__setitem__(0, ["Format", "TBD"]),
    "placeholder brackets": lambda c: c["datasets"][0].update(description="Delivered to <bucket>."),
    "wrong cell count": lambda c: c["datasets"][0]["blocks"][0]["rows"].append(["Partner 3", "4", "20"]),
    "specs facts without samples": lambda c: c["datasets"][0]["blocks"][1]["rows"].pop(),
    "specs table without samples": lambda c: c["datasets"][1]["blocks"][0]["rows"].pop(),
    "unknown block type": lambda c: c["datasets"][0]["blocks"][0].update(type="chart"),
    "missing customer": lambda c: c.pop("customer"),
}
for name, change in BAD.items():
    code, log, page = build(edited(change))
    expect(f"stops on {name}", code == 1 and not page and "problem(s)" in log, log)

# a forbidden name stops the build; a name inside another word does not
names = TMP / "names.txt"
names.write_text("Northwind Media\nAcme\n")
code, log, page = build(edited(lambda c: c["datasets"][0].update(description="Studio programs from northwind media.")), "--forbid", str(names))
expect("stops on forbidden name", code == 1 and "forbidden name 'Northwind Media'" in log, log)
code, log, page = build(edited(lambda c: c["datasets"][0].update(description="Programs from the Acmeville studio.")), "--forbid", str(names))
expect("name inside a word passes", code == 0, log)

# no logo URL: the doc builds without a logo and says so
plain = TMP / "brand.json"
plain.write_text(json.dumps(dict(brand, logo_url="")))
code, log, page = build(EXAMPLE, "--brand", str(plain))
expect("no logo url builds without logo", code == 0 and "<img" not in page and "no logo" in log, log)

print(f"\n{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
