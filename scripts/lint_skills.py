"""Structure checks for skills and plugin manifests. See AGENTS.md, hard rules."""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
MAX_LINES = 500


def parse_frontmatter(text):
    """Return the frontmatter of a SKILL.md as a flat dict, or None."""
    if not text.startswith("---\n"):
        return None
    end = text.find("\n---", 4)
    if end == -1:
        return None
    fields = {}
    for line in text[4:end].splitlines():
        key, sep, value = line.partition(":")
        if sep and not line.startswith((" ", "\t")):
            fields[key.strip()] = value.strip()
    return fields


def check_skill(skill_md):
    """Return the errors for one SKILL.md."""
    errors = []
    rel = skill_md.relative_to(ROOT)
    text = skill_md.read_text()
    fields = parse_frontmatter(text)
    if fields is None:
        return [f"{rel}: missing frontmatter"]
    name = fields.get("name", "")
    folder = skill_md.parent.name
    if not fields.get("description"):
        errors.append(f"{rel}: missing description")
    if name != folder:
        errors.append(f"{rel}: name '{name}' does not equal folder '{folder}'")
    if not NAME_RE.match(folder):
        errors.append(f"{rel}: folder name must be lowercase, digits, hyphens")
    if len(text.splitlines()) > MAX_LINES:
        errors.append(f"{rel}: over {MAX_LINES} lines")
    return errors


def check_plugins():
    """Return the errors for the marketplace and plugin manifests."""
    errors = []
    marketplace = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text())
    listed = {p["source"].removeprefix("./") for p in marketplace["plugins"]}
    on_disk = {str(p.relative_to(ROOT)) for p in (ROOT / "plugins").iterdir() if p.is_dir()}
    for missing in sorted(on_disk - listed):
        errors.append(f"{missing}: not listed in marketplace.json")
    for source in sorted(listed):
        manifest = ROOT / source / ".claude-plugin/plugin.json"
        if not manifest.is_file():
            errors.append(f"{source}: missing .claude-plugin/plugin.json")
    return errors


def check_layout():
    """Return the errors for SKILL.md files outside the allowed location."""
    allowed = set(ROOT.glob("plugins/*/skills/*/SKILL.md")) | {ROOT / "_template/SKILL.md"}
    stray = [p for p in ROOT.rglob("SKILL.md") if p not in allowed and ".git" not in p.parts]
    return [f"{p.relative_to(ROOT)}: must be at plugins/<group>/skills/<name>/SKILL.md" for p in stray]


def main():
    """Run every check and exit non-zero on any error."""
    errors = check_plugins() + check_layout()
    for skill_md in sorted(ROOT.glob("plugins/*/skills/*/SKILL.md")):
        errors += check_skill(skill_md)
    for error in errors:
        print(error)
    print(f"{len(errors)} error(s)")
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
