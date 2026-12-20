FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

COPY pyproject.toml ./
RUN uv sync --no-dev --no-install-project

COPY src/ ./src/
COPY mcp_servers/ ./mcp_servers/
COPY configs/ ./configs/
COPY static/ ./static/
COPY workspace/ ./workspace/
COPY Agent기능PRD.md ./

RUN uv sync --no-dev && useradd -m -u 1000 nexus && mkdir -p /app/data && chown -R nexus:nexus /app
USER nexus

EXPOSE 8000

CMD ["uv", "run", "nexus-agent", "serve", "--host", "0.0.0.0", "--port", "8000"]
