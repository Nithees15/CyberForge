#!/usr/bin/env bash
# =============================================================================
# Run every quality gate. This is what CI runs, and what you should run before
# opening a PR.
#
#     ./scripts/verify.sh          all checks
#     ./scripts/verify.sh backend  backend only
#     ./scripts/verify.sh frontend frontend only
# =============================================================================
set -uo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1

TARGET="${1:-all}"
FAILURES=()

blue()  { printf '\033[0;34m%s\033[0m\n' "$*"; }
green() { printf '\033[0;32m%s\033[0m\n' "$*"; }
red()   { printf '\033[0;31m%s\033[0m\n' "$*"; }

step() {
    local name="$1"; shift
    blue "──► ${name}"
    if "$@"; then
        green "    ok"
    else
        red   "    FAILED"
        FAILURES+=("$name")
    fi
    echo
}

if [[ "$TARGET" == "all" || "$TARGET" == "backend" ]]; then
    echo "=== Backend ==="
    ( cd apps/backend && step "ruff lint"     ruff check . )
    ( cd apps/backend && step "ruff format"   ruff format --check . )
    ( cd apps/backend && step "mypy"          mypy app )
    ( cd apps/backend && step "pytest"        pytest -q )
    # Catches a model change that was never turned into a migration — the
    # failure mode is a deploy that starts and then errors on first query.
    ( cd apps/backend && step "alembic drift"  alembic check )
fi

if [[ "$TARGET" == "all" || "$TARGET" == "frontend" ]]; then
    echo "=== Frontend ==="
    step "typecheck"  npm run typecheck --workspace @cyberforge/frontend
    step "vitest"     npm run test      --workspace @cyberforge/frontend
    step "build"      npm run build     --workspace @cyberforge/frontend
fi

if [[ "$TARGET" == "all" ]]; then
    echo "=== Infrastructure ==="
    step "compose config"     docker compose config --quiet
    step "monitoring profile" docker compose --profile monitoring config --quiet
    step "worker profile"     docker compose --profile worker config --quiet
    if command -v helm >/dev/null 2>&1; then
        step "helm lint" helm lint deploy/helm/cyberforge             --set secretKey=lint-only --set postgresql.password=lint-only
    else
        echo "──► helm lint"
        echo "    skipped (helm not installed)"
        echo
    fi
fi

echo "─────────────────────────────────────────"
if [[ ${#FAILURES[@]} -eq 0 ]]; then
    green "All checks passed."
    exit 0
fi

red "${#FAILURES[@]} check(s) failed:"
printf '  - %s\n' "${FAILURES[@]}"
exit 1
