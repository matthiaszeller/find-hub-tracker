# Build context is the repo root: docker compose build (see compose.yaml).
# Only the contract and tracker packages are copied: no gateway (GPL) code, no secrets.
FROM python:3.15-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1

WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY packages/contract packages/contract
COPY packages/tracker packages/tracker
RUN uv sync --frozen --no-dev --no-editable --package findhub-tracker

ARG UID=1000
RUN useradd --uid ${UID} --create-home app && mkdir -p /data && chown app /data
USER app

CMD ["findhub-tracker", "run"]
