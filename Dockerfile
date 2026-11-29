# syntax=docker/dockerfile:1

# ==============================================================================
# Stage 1: Builder (installs dependencies into isolated /opt/venv)
# ==============================================================================
FROM python:3.13-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /build

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY pyproject.toml README.md ./
COPY src/ ./src/

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir .


# ==============================================================================
# Stage 2: Minimal Non-Root Runtime (sentinel:sentinel, UID/GID 10001)
# ==============================================================================
FROM python:3.13-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    PORT=8080 \
    DB_PATH=/app/data/real_ledger.db \
    AUDIT_LOG_DIR=/app/audit_logs

RUN groupadd --gid 10001 sentinel \
    && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin sentinel

WORKDIR /app

COPY --from=builder /opt/venv /opt/venv
COPY config/ ./config/
COPY prompts/ ./prompts/

RUN mkdir -p /app/data /app/audit_logs \
    && chown -R sentinel:sentinel /app

USER 10001:10001

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=3)"]

CMD ["real-estate-deal-desk-mcp", "serve-sse", "--host", "0.0.0.0", "--port", "8080"]
