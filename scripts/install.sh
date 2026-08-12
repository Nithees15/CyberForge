#!/usr/bin/env bash
#
# CyberForge single-host installer.
#
#   ./scripts/install.sh
#
# Idempotent: safe to re-run. It generates secrets on first run and leaves an
# existing .env alone afterwards, so re-running never invalidates live sessions
# or makes stored encrypted secrets unreadable.
#
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

BOLD=$'\033[1m'; DIM=$'\033[2m'; RED=$'\033[31m'; GREEN=$'\033[32m'; YELLOW=$'\033[33m'; RESET=$'\033[0m'

step() { printf '%s==>%s %s\n' "$BOLD" "$RESET" "$1"; }
ok()   { printf '  %s✓%s %s\n' "$GREEN" "$RESET" "$1"; }
warn() { printf '  %s!%s %s\n' "$YELLOW" "$RESET" "$1"; }
die()  { printf '  %s✗%s %s\n' "$RED" "$RESET" "$1" >&2; exit 1; }

# --------------------------------------------------------------- preflight

step "Checking prerequisites"

command -v docker >/dev/null 2>&1 || die "docker is not installed — see https://docs.docker.com/get-docker/"

if docker compose version >/dev/null 2>&1; then
  COMPOSE=(docker compose)
elif command -v docker-compose >/dev/null 2>&1; then
  COMPOSE=(docker-compose)
else
  die "docker compose is not available (needs Docker Compose v2 or docker-compose)"
fi
ok "docker and compose present"

docker info >/dev/null 2>&1 || die "cannot talk to the Docker daemon — is it running, and is your user in the docker group?"
ok "docker daemon reachable"

# The backend manages lab containers through the mounted socket. Without a
# matching group id it would have to run as root, which is worse.
#
# Ask through a throwaway container first. That is the only vantage point that
# sees the socket exactly as the backend will: on a Linux host it agrees with
# the `docker` group, but under Docker Desktop the daemon lives in its own VM
# and presents the socket as root:root (gid 0) — which neither `getent` nor a
# host-side `stat` would ever reveal.
if [ -z "${DOCKER_GID:-}" ]; then
  DOCKER_GID="$(docker run --rm -v /var/run/docker.sock:/var/run/docker.sock \
    alpine:3.21 stat -c '%g' /var/run/docker.sock 2>/dev/null || true)"

  case "$DOCKER_GID" in
    ''|*[!0-9]*)
      if command -v getent >/dev/null 2>&1 && getent group docker >/dev/null 2>&1; then
        DOCKER_GID="$(getent group docker | cut -d: -f3)"
      elif [ -S /var/run/docker.sock ]; then
        DOCKER_GID="$(stat -c '%g' /var/run/docker.sock 2>/dev/null || stat -f '%g' /var/run/docker.sock)"
      else
        DOCKER_GID=999
        warn "could not detect the docker group id; defaulting to 999"
      fi
      ;;
  esac
fi
ok "docker group id: $DOCKER_GID"

AVAILABLE_MB=$(free -m 2>/dev/null | awk '/^Mem:/{print $7}' || echo "")
if [ -n "$AVAILABLE_MB" ] && [ "$AVAILABLE_MB" -lt 2048 ]; then
  warn "only ${AVAILABLE_MB} MB of memory available — CyberForge itself needs ~600 MB, labs need more"
fi

# ------------------------------------------------------------------ secrets

step "Configuring"

generate_secret() {
  if command -v openssl >/dev/null 2>&1; then
    openssl rand -hex 32
  else
    # /dev/urandom is available everywhere this script runs; tr strips the
    # bytes that are not hex digits.
    LC_ALL=C tr -dc 'a-f0-9' < /dev/urandom | head -c 64
  fi
}

if [ -f .env ]; then
  ok ".env already exists — leaving it untouched"
  warn "regenerating CYBERFORGE_SECRET_KEY would invalidate sessions and make stored TOTP/OIDC secrets unreadable"
else
  [ -f .env.example ] || die ".env.example is missing; is this a complete checkout?"

  # Build in a scratch file and move it into place only once every secret is
  # substituted. Writing .env first and editing after meant a failure part-way
  # left a .env full of the example placeholders — which the `[ -f .env ]`
  # branch above would then honour on the next run, starting the stack with
  # `dev-only-insecure-secret-key-change-me`.
  SCRATCH=.env.partial
  trap 'rm -f "$SCRATCH" "$SCRATCH.tmp"' EXIT
  cp .env.example "$SCRATCH"
  chmod 600 "$SCRATCH"

  SECRET_KEY="$(generate_secret)"
  POSTGRES_PASSWORD="$(generate_secret | head -c 24)"
  MINIO_PASSWORD="$(generate_secret | head -c 24)"
  ADMIN_PASSWORD="$(generate_secret | head -c 16)"

  # Portable in-place edit: BSD sed and GNU sed disagree about -i.
  replace() {
    local key="$1" value="$2"
    if grep -q "^${key}=" "$SCRATCH"; then
      sed "s|^${key}=.*|${key}=${value}|" "$SCRATCH" > "$SCRATCH.tmp" && mv "$SCRATCH.tmp" "$SCRATCH"
    else
      printf '%s=%s\n' "$key" "$value" >> "$SCRATCH"
    fi
  }

  replace CYBERFORGE_SECRET_KEY "$SECRET_KEY"
  replace POSTGRES_PASSWORD "$POSTGRES_PASSWORD"
  replace MINIO_ROOT_PASSWORD "$MINIO_PASSWORD"
  replace CYBERFORGE_BOOTSTRAP_ADMIN_PASSWORD "$ADMIN_PASSWORD"
  replace DOCKER_GID "$DOCKER_GID"

  mv "$SCRATCH" .env
  trap - EXIT
  chmod 600 .env
  ok "generated .env with fresh secrets (mode 600)"

  cat <<EOF

  ${BOLD}First administrator${RESET}
    username: admin
    password: ${ADMIN_PASSWORD}

  ${DIM}Stored in .env as CYBERFORGE_BOOTSTRAP_ADMIN_PASSWORD. Change it after
  signing in, then enable two-factor authentication under Security.${RESET}

EOF
fi

# Reconcile rather than only append: DOCKER_GID is not a secret, and a stale
# value silently costs the platform its Docker connection.
if grep -q '^DOCKER_GID=' .env; then
  if ! grep -q "^DOCKER_GID=${DOCKER_GID}$" .env; then
    sed "s|^DOCKER_GID=.*|DOCKER_GID=${DOCKER_GID}|" .env > .env.tmp && mv .env.tmp .env
    ok "DOCKER_GID updated to ${DOCKER_GID}"
  fi
else
  printf 'DOCKER_GID=%s\n' "$DOCKER_GID" >> .env
fi

# -------------------------------------------------------------------- build

step "Building images (first run takes a few minutes)"
"${COMPOSE[@]}" build --pull
ok "images built"

step "Starting the stack"
"${COMPOSE[@]}" up -d
ok "containers started"

# ------------------------------------------------------------------- verify

step "Waiting for the API to become ready"

BACKEND_PORT="$(grep -E '^BACKEND_HOST_PORT=' .env | cut -d= -f2 || true)"
BACKEND_PORT="${BACKEND_PORT:-8000}"
FRONTEND_PORT="$(grep -E '^FRONTEND_HOST_PORT=' .env | cut -d= -f2 || true)"
FRONTEND_PORT="${FRONTEND_PORT:-3000}"

READY=0
for _ in $(seq 1 60); do
  if curl -fsS "http://localhost:${BACKEND_PORT}/health/ready" >/dev/null 2>&1; then
    READY=1
    break
  fi
  sleep 2
done

if [ "$READY" -eq 1 ]; then
  ok "API is ready"
  # /health/ready reports per-dependency status; surface it rather than
  # claiming success when Redis or MinIO is degraded.
  HEALTH="$(curl -fsS "http://localhost:${BACKEND_PORT}/health/ready" 2>/dev/null || true)"
  if [ -n "$HEALTH" ] && command -v python3 >/dev/null 2>&1; then
    printf '%s' "$HEALTH" | python3 - <<'PYTHON' || true
import json
import sys

report = json.load(sys.stdin)
print(f"  status: {report['status']}")
for component in report.get("components", []):
    print(f"    {component['name']}: {component['status']}")
PYTHON
  fi
else
  warn "the API did not become ready within 120s"
  warn "check the logs:  ${COMPOSE[*]} logs backend"
  exit 1
fi

cat <<EOF

${GREEN}${BOLD}CyberForge is running.${RESET}

  Application   http://localhost:${FRONTEND_PORT}
  API docs      http://localhost:${BACKEND_PORT}/docs
  Health        http://localhost:${BACKEND_PORT}/health/ready

  Logs          ${COMPOSE[*]} logs -f backend
  Stop          ${COMPOSE[*]} down
  Reset         ${COMPOSE[*]} down -v      ${DIM}(deletes all data)${RESET}

  Monitoring    ${COMPOSE[*]} --profile monitoring up -d
  Split worker  ${COMPOSE[*]} --profile worker up -d

EOF
