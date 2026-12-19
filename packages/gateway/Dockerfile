# Build context is the repo root: docker compose build (see compose.yaml).
FROM python:3.15-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1

WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY packages/contract packages/contract
COPY packages/gateway packages/gateway
# Without the [auth] extra: no browser login in the container.
RUN uv sync --frozen --no-dev --no-editable --package findhub-gateway

ARG UID=1000
RUN useradd --uid ${UID} --create-home app && mkdir -p /data/secrets && chown -R app /data
USER app

EXPOSE 8080
CMD ["findhub-gateway"]
