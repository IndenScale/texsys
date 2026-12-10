# Headless offline evaluation base image for Harbor / Terminal-Bench tasks.
FROM docker.io/library/python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_NO_CONFIG=1 \
    UV_DEFAULT_INDEX="https://pypi.org/simple" \
    PATH="/opt/texsys/.venv/bin:/root/.local/bin:${PATH}"

RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates curl jq \
    && rm -rf /var/lib/apt/lists/* \
    && curl -LsSf https://astral.sh/uv/install.sh | sh

WORKDIR /opt/texsys
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
COPY packages ./packages

RUN uv sync --locked --no-group docs-lint \
    && chmod -R a-w /opt/texsys/src /opt/texsys/packages

WORKDIR /workspace
CMD ["/bin/bash"]
