.PHONY: check lint fmt types test sync imports

sync:
	uv sync --all-packages

lint:
	uv run ruff check .
	uv run ruff format --check .

fmt:
	uv run ruff check --fix .
	uv run ruff format .

types:
	uv run mypy

test:
	uv run pytest

# One import-linter config per package (packages/<pkg>/.importlinter), added by the
# layout phases R06 (tracker) and R10 (gateway).
imports:
	@set -e; for cfg in packages/*/.importlinter; do \
		[ -e "$$cfg" ] || continue; \
		echo "lint-imports $$cfg"; uv run lint-imports --config "$$cfg"; \
	done

check: lint imports types test

.PHONY: stats
stats:
	uv run python scripts/arch_stats.py
