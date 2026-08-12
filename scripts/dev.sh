#!/usr/bin/env bash
# =============================================================================
# Start a local development environment.
#
#     ./scripts/dev.sh          infrastructure + instructions
#     ./scripts/dev.sh setup    first-time setup
#     ./scripts/dev.sh reset    DESTROY all local data and start fresh
# =============================================================================
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1

blue()  { printf '\033[0;34m%s\033[0m\n' "$*"; }
green() { printf '\033[0;32m%s\033[0m\n' "$*"; }
red()   { printf '\033[0;31m%s\033[0m\n' "$*"; }

ensure_env() {
    if [[ ! -f .env ]]; then
        blue "Creating .env from .env.example"
        cp .env.example .env
        green "Created .env — review it before deploying anywhere real."
    fi
}

case "${1:-start}" in
    setup)
        ensure_env
        blue "Creating the Python virtual environment"
        python3 -m venv .venv
        # shellcheck disable=SC1091
        source .venv/bin/activate
        pip install --upgrade pip --quiet
        pip install -e "apps/backend[dev]" -e sdk/python

        blue "Installing npm workspaces"
        npm install

        blue "Starting infrastructure"
        docker compose up -d postgres redis minio

        blue "Waiting for PostgreSQL"
        until docker compose exec -T postgres pg_isready -U cyberforge >/dev/null 2>&1; do
            sleep 1
        done

        blue "Applying migrations"
        ( cd apps/backend && alembic upgrade head )

        green "Setup complete."
        echo
        echo "  Backend:   cd apps/backend && uvicorn app.main:app --reload"
        echo "  Frontend:  npm run dev"
        ;;

    reset)
        red "This DESTROYS all local CyberForge data: database, object storage, volumes."
        read -r -p "Type 'reset' to confirm: " confirmation
        [[ "$confirmation" == "reset" ]] || { echo "Aborted."; exit 1; }

        docker compose --profile monitoring down -v
        blue "Recreating infrastructure"
        docker compose up -d postgres redis minio
        until docker compose exec -T postgres pg_isready -U cyberforge >/dev/null 2>&1; do
            sleep 1
        done
        ( cd apps/backend && alembic upgrade head )
        green "Reset complete. The bootstrap administrator is recreated on next backend start."
        ;;

    start|*)
        ensure_env
        blue "Starting infrastructure (postgres, redis, minio)"
        docker compose up -d postgres redis minio
        green "Ready."
        echo
        echo "  Backend:   cd apps/backend && uvicorn app.main:app --reload"
        echo "  Frontend:  npm run dev              → http://localhost:5173"
        echo "  API docs:  http://localhost:8000/docs"
        ;;
esac
