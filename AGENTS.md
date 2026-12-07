# aven-skills

Shared Claude skills for the Aven team. A skill is a folder with a
`SKILL.md` and optional helper files. Claude loads the skill when the
task matches its description.

## Writing style

Write all skills, documents, comments, commit messages, and PR text in
Simplified Technical English (ASD-STE100), applied at about 80%:

1. Keep sentences short: 20 words or less.
2. Give one instruction per sentence.
3. Use the active voice and the present tense.
4. Use the same word for the same thing. Do not vary words for style.
5. Use lists instead of dense prose.

Use American spelling.

## Hard rules

CI runs `scripts/lint_skills.py`. Rules 1 to 3 are enforced there. The
others are enforced in review.

1. A skill lives at `plugins/<group>/skills/<skill-name>/SKILL.md`. Claude
   Code does not find skills nested deeper than that.
2. The frontmatter has `name` and `description`. `name` equals the folder
   name: lowercase, digits, and hyphens.
3. `SKILL.md` is 500 lines or less. Move long reference material into
   files next to it and link them.
4. No secrets in a skill. Point to SSM or to a local config path.
5. No customer or partner names in example outputs or sample text.
   Use "Partner 1", "Customer A".
6. A skill states every bucket, database, or external service it writes
   to. Read-only skills say so.
7. Helper scripts live inside the skill folder. A skill never imports
   from another skill.
8. Org-specific values (bucket names, credential paths, hosts, partner
   and customer lists) live in a private config folder outside this repo.
   Ship a `config.example.json` with placeholder values. This repo is
   public.

## Conventions

- **Groups:** `delivery` (staging and checking deliveries), `datasets`
  (dataset QA, census, eval), `customers` (customer-specific workflows),
  `other`. Add a group only when a skill does not fit any of these.
- **Description:** the description decides when the skill triggers. Say
  what the skill does and when to use it. Name the words a user types.
- **Destructive steps:** a skill that deletes, overwrites, or sends
  something external tells Claude to confirm with the user first.
- **Scripts:** pin dependencies in the script header or a
  `requirements.txt` in the skill folder. Pass buckets and paths as
  parameters.
- **Index:** every skill has a row in the README skill index.
- **Git:** never push to `main`. Branch, open a PR, and merge when CI is
  green.

## Dev loop

    make lint        # structure checks, same as CI
    make test        # every tests/<skill>/run_tests.py

Tests for a skill live in `tests/<skill-name>/run_tests.py`. They use
invented names and a throwaway config. They never read the private config.

Test a skill by hand before the PR. Install the marketplace from your
local clone, start a new Claude session, and give it a prompt that must
trigger the skill. Also try one prompt that must not trigger it.

## Landmines

None yet. Add one only with the incident that earned it.

## Maintaining this file

Add a rule only when it is enforced or about to be. Keep this file short.
