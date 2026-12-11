# aven-skills

Shared Claude skills for the Aven team. Each skill packages one repeatable
workflow: staging a delivery, checking a dataset, answering a customer
request. Read [AGENTS.md](AGENTS.md) for the rules.

## Install

Add this repo as a plugin marketplace, then install the groups you need:

    /plugin marketplace add avenlabsdata/aven-skills
    /plugin install aven-delivery@aven-skills

To work on a skill locally, point Claude Code at your clone instead:

    /plugin marketplace add /path/to/aven-skills

## Add a skill

1. Pick the group: `delivery`, `datasets`, `customers`, or `other`.
2. Copy the template into the group:

       cp -r _template plugins/<group>/skills/<skill-name>

3. Edit `SKILL.md`. Put helper scripts in the same folder.
4. Run `make lint`.
5. Add a row to the index below. Open a PR.

## Layout

| Path | What |
|---|---|
| `.claude-plugin/marketplace.json` | Lists the plugins. One plugin per group. |
| `plugins/<group>/` | One plugin. Its skills are in `skills/<skill-name>/SKILL.md`. |
| `_template/` | Starting point for a new skill. |
| `scripts/lint_skills.py` | Structure checks. CI runs it on every PR. |
| `tests/<skill-name>/` | Tests for a skill, outside the installed folder. `make test` runs them. |

## Skill index

| Skill | Group | What it does |
|---|---|---|
| [stage-delivery](plugins/delivery/skills/stage-delivery/) | delivery | Stage, check and record a customer delivery or sample set. Needs a private config folder. |
| [dataset-spec-sheet](plugins/customers/skills/dataset-spec-sheet/) | customers | Create a branded Google Doc that describes datasets for a customer, and review one before it goes out. Needs the Google Drive, Google Docs and Notion connectors. |
