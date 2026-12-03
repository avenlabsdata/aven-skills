# Human and agent entry points. CI runs the same checks.

lint:
	python3 scripts/lint_skills.py

.PHONY: lint
