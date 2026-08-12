#!/usr/bin/env bash
# =============================================================================
# Backend container entrypoint.
#
# Waits for PostgreSQL, applies migrations, then hands off to the CMD.
#
# Migrations run here rather than in a separate init container so that
# `docker compose up` is genuinely all that is required — the brief's "no manual
# setup" requirement. With a single backend replica this is safe; a multi-replica
# deployment should run `alembic upgrade head` as a one-shot job instead, which
# the deployment guide documents.
# =============================================================================
set -euo pipefail

log() { printf '[entrypoint] %s\n' "$*" >&2; }

DB_HOST="${POSTGRES_HOST:-postgres}"
DB_PORT="${POSTGRES_PORT:-5432}"
WAIT_TIMEOUT="${CYBERFORGE_DB_WAIT_TIMEOUT:-60}"

log "waiting for PostgreSQL at ${DB_HOST}:${DB_PORT} (timeout ${WAIT_TIMEOUT}s)"

elapsed=0
until python - "$DB_HOST" "$DB_PORT" <<'PY'
import socket
import sys

host, port = sys.argv[1], int(sys.argv[2])
with socket.socket() as sock:
    sock.settimeout(2)
    sys.exit(0 if sock.connect_ex((host, port)) == 0 else 1)
PY
do
    elapsed=$((elapsed + 2))
    if [ "$elapsed" -ge "$WAIT_TIMEOUT" ]; then
        log "ERROR: PostgreSQL did not become reachable within ${WAIT_TIMEOUT}s"
        log "       check the 'postgres' service and POSTGRES_* environment variables"
        exit 1
    fi
    sleep 2
done

log "PostgreSQL is reachable"

if [ "${CYBERFORGE_RUN_MIGRATIONS:-true}" = "true" ]; then
    log "applying database migrations"
    if ! alembic upgrade head; then
        log "ERROR: migrations failed — refusing to start against an unmigrated database"
        exit 1
    fi
    log "migrations applied"
else
    log "CYBERFORGE_RUN_MIGRATIONS=false — skipping migrations"
fi

log "starting: $*"
exec "$@"
