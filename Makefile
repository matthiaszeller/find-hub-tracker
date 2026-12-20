.PHONY: check lint fmt types test sync imports arch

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
		echo "lint-imports $$cfg"; uv run lint-imports "$$cfg"; \
	done

# Architecture docs must still match the code (docs/arch/*.md anchors).
arch:
	uv run python scripts/check_arch_docs.py

check: lint imports arch types test

.PHONY: stats
stats:
	uv run python scripts/arch_stats.py
