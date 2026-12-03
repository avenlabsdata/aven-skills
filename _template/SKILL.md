---
name: skill-name
description: One or two sentences. Say what the skill does and when to use it. Name the words a user types, for example "stage a delivery" or "is this sample ready".
---

# Skill name

- **Owner:** who maintains this skill.
- **Writes to:** every bucket, database, or external service this skill
  changes. Write "read-only" if it changes nothing.

## When to use

- The situations that must trigger this skill.
- The situations that look similar but must not trigger it.

## Steps

1. One instruction per step.
2. Before a step that deletes, overwrites, or sends something external,
   confirm with the user.

## Files

- `scripts/example.py`: what it does and how to call it. Delete this
  section if the skill has no helper files.

## Landmines

- Known traps, each with the incident that revealed it. Delete this
  section if there are none.
