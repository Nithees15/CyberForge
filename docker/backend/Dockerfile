# =============================================================================
# CyberForge backend image
#
# Multi-stage: the builder compiles wheels (some dependencies need a C
# toolchain — argon2-cffi, asyncpg), the runtime installs only those wheels.
# The result carries no compiler, which cuts image size and attack surface.
# =============================================================================

# --------------------------------------------------------------- builder ----
FROM python:3.11-slim-bookworm AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential \
        libpq-dev \
        libffi-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /build

# Copy only the dependency manifest first, so the (slow) wheel build is cached
# and reused whenever application code changes but dependencies do not.
COPY apps/backend/pyproject.toml ./pyproject.toml
COPY apps/backend/README.md ./README.md
RUN mkdir -p app && touch app/__init__.py

RUN python -m pip install --upgrade pip setuptools wheel \
    && pip wheel --wheel-dir /wheels .

# --------------------------------------------------------------- runtime ----
FROM python:3.11-slim-bookworm AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libpq5 \
        curl \
        tini \
    && rm -rf /var/lib/apt/lists/*

# Run as an unprivileged user. The `docker` group id is passed in at build time
# so the container can read the mounted Docker socket without running as root —
# `DOCKER_GID` must match the host's docker group (see compose).
ARG DOCKER_GID=999
RUN groupadd --system --gid 1001 cyberforge \
    && useradd --system --uid 1001 --gid cyberforge --create-home cyberforge \
    && (groupadd --system --gid ${DOCKER_GID} dockersock 2>/dev/null || true) \
    && usermod -aG ${DOCKER_GID} cyberforge 2>/dev/null || true

WORKDIR /app

COPY --from=builder /wheels /wheels
RUN pip install --no-index --find-links=/wheels /wheels/*.whl && rm -rf /wheels

COPY --chown=cyberforge:cyberforge apps/backend/app ./app
COPY --chown=cyberforge:cyberforge apps/backend/alembic ./alembic
COPY --chown=cyberforge:cyberforge apps/backend/alembic.ini ./alembic.ini
COPY --chown=cyberforge:cyberforge apps/backend/pyproject.toml ./pyproject.toml
COPY --chown=cyberforge:cyberforge sdk/python ./sdk/python
COPY --chown=cyberforge:cyberforge docker/backend/entrypoint.sh /usr/local/bin/entrypoint.sh

# The plugin SDK is a real package plugins import; install it so a plugin's
# `from cyberforge_sdk import ...` resolves.
RUN pip install --no-deps -e ./sdk/python \
    && chmod +x /usr/local/bin/entrypoint.sh \
    && mkdir -p /var/lib/cyberforge/storage /app/plugins \
    && chown -R cyberforge:cyberforge /var/lib/cyberforge /app

USER cyberforge

EXPOSE 8000

# The readiness probe reports `degraded` (HTTP 200) when an optional dependency
# is down, and `unhealthy` (503) only when PostgreSQL is unreachable — so a
# Redis outage does not make Docker restart a perfectly serviceable container.
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD curl -fsS http://localhost:8000/health/ready || exit 1

# tini reaps zombies — uvicorn's thread pool spawns short-lived children when
# talking to the Docker socket.
ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/entrypoint.sh"]

# One worker by default (ADR-0025): idle memory matters more than peak
# concurrency for a local-first, single-operator platform.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-access-log"]
