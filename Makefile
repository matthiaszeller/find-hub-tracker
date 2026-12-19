.PHONY: check lint fmt types test sync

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

check: lint types test

.PHONY: stats
stats:
	uv run python scripts/arch_stats.py
