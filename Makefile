# Human and agent entry points. CI runs the same checks.

lint:
	python3 scripts/lint_skills.py

test:
	for t in tests/*/run_tests.py; do python3 $$t || exit 1; done

.PHONY: lint test
