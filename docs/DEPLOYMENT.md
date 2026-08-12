# Deployment

Three supported shapes, in order of how most people run this:

| | Labs work? | Use it when |
| --- | --- | --- |
| [Single host (Docker Compose)](#standard-deployment) | yes | Normal. One machine, full platform. |
| [Kubernetes (Helm)](#kubernetes) | opt-in | Shared install, HA control plane. |
| [Air-gapped](#air-gapped-installation) | yes | No outbound network. |

---

## Guided install

```bash
./scripts/install.sh          # Linux / macOS
.\scripts\install.ps1         # Windows
```

Checks prerequisites, generates secrets, builds, starts, waits for readiness and
prints the first administrator's password. Idempotent — re-running leaves an
existing `.env` alone, because regenerating `CYBERFORGE_SECRET_KEY` would
invalidate every session **and** make stored TOTP and OIDC secrets unreadable
(ADR-0034).

## Standard deployment

```bash
cp .env.example .env
# edit .env — see the hardening checklist below
docker compose up -d
```

That is the whole procedure. Migrations run automatically from the backend
entrypoint, so there is no manual setup step.

```bash
docker compose ps                   # all services healthy?
curl localhost:8000/health/ready    # dependency detail
docker compose logs -f backend
```

With observability:

```bash
docker compose --profile monitoring up -d
```

The monitoring stack is a separate profile (ADR-0032) because Prometheus,
Grafana, Loki and Promtail add roughly 400 MB resident — a meaningful fraction of
what a laptop can give to labs. Metrics are exposed on `/metrics` regardless, so
an existing Prometheus can scrape CyberForge without running the bundled stack.

---

## Services

| Service | Image | Port | Required | Notes |
| ------- | ----- | ---- | -------- | ----- |
| postgres | `postgres:16-alpine` | 5432 | **yes** | Tuned for a workstation: 128 MB shared buffers, 60 connections |
| redis | `redis:7-alpine` | 6379 | no | 128 MB cap, LRU eviction, no persistence |
| minio | `minio:RELEASE.2024-12-18` | 9000/9001 | no | Falls back to filesystem storage |
| backend | built | 8000 | **yes** | One uvicorn worker (ADR-0025) |
| frontend | built (nginx) | 3000→8080 | **yes** | Serves the SPA and proxies `/api` |
| prometheus | `prom/prometheus:v3.1.0` | 9090 | profile | 15-day retention |
| grafana | `grafana/grafana:11.4.0` | 3001 | profile | Datasources and dashboard provisioned |
| loki | `grafana/loki:3.3.2` | 3100 | profile | Filesystem-backed, 7-day retention |
| promtail | `grafana/promtail:3.3.2` | — | profile | Docker service discovery |

---

## Configuration

Every setting lives in `.env`. `.env.example` documents all of them.

### Must change before exposing the deployment

```bash
python -c "import secrets; print(secrets.token_urlsafe(64))"
```

```bash
CYBERFORGE_SECRET_KEY=<generated>          # invalidates all existing tokens
CYBERFORGE_BOOTSTRAP_ADMIN_PASSWORD=<strong>
POSTGRES_PASSWORD=<strong>
MINIO_ROOT_PASSWORD=<strong>
GRAFANA_ADMIN_PASSWORD=<strong>
```

### Production mode

```bash
CYBERFORGE_ENV=production        # hides /docs and /redoc, enables HSTS
CYBERFORGE_DEBUG=false
CYBERFORGE_LOG_FORMAT=json       # one JSON object per line, for Loki
CYBERFORGE_REFRESH_COOKIE_SECURE=true      # requires HTTPS
CYBERFORGE_CORS_ORIGINS=https://cyberforge.example.com
```

### Docker access

`DOCKER_GID` must match the host's docker group, or the container cannot read the
mounted socket:

```bash
echo "DOCKER_GID=$(getent group docker | cut -d: -f3)" >> .env
```

On **macOS with Docker Desktop** the socket is owned differently; the default
usually works. On **Windows**, Docker Desktop exposes a named pipe and the
backend defaults to it automatically.

### Memory footprint

| Configuration | Approximate resident |
| ------------- | -------------------- |
| Backend alone | ~120 MB |
| Core stack (postgres + redis + minio + backend + frontend) | ~500 MB |
| Core + monitoring | ~900 MB |

Trimming further:

```bash
CYBERFORGE_REDIS_OPTIONAL=true         # then remove the redis service entirely
CYBERFORGE_STORAGE_BACKEND=filesystem  # then remove the minio service
CYBERFORGE_METRICS_ENABLED=false       # if you never scrape
```

The backend performs **no background work when idle** (ADR-0009) — resource
samples are computed on demand. Leave
`CYBERFORGE_RESOURCE_HISTORY_ENABLED=false` unless you want the timeseries.

---

## HTTPS

CyberForge does not terminate TLS. Put a reverse proxy in front:

```nginx
server {
    listen 443 ssl http2;
    server_name cyberforge.example.com;

    ssl_certificate     /etc/letsencrypt/live/cyberforge.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/cyberforge.example.com/privkey.pem;

    location / {
        proxy_pass http://localhost:3000;
        proxy_set_header Host              $host;
        proxy_set_header X-Real-IP         $remote_addr;
        proxy_set_header X-Forwarded-For   $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;   # required for secure cookies
        client_max_body_size 512m;
    }
}
```

Then set `CYBERFORGE_REFRESH_COOKIE_SECURE=true` and update
`CYBERFORGE_CORS_ORIGINS`.

`X-Forwarded-For` matters beyond logging: rate limiting and the audit trail both
use it to identify the real client.

---

## Backup

Two things hold state: **PostgreSQL** (everything structural) and **MinIO**
(snapshot manifests, reports, uploads).

```bash
#!/usr/bin/env bash
set -euo pipefail
BACKUP_DIR="/backups/cyberforge/$(date +%Y%m%d-%H%M%S)"
mkdir -p "$BACKUP_DIR"

docker compose exec -T postgres \
    pg_dump -U cyberforge -Fc cyberforge > "$BACKUP_DIR/database.dump"

docker run --rm \
    -v cyberforge-minio-data:/data:ro \
    -v "$BACKUP_DIR":/backup \
    alpine tar czf /backup/minio.tar.gz -C /data .

cp .env "$BACKUP_DIR/env.backup"     # contains SECRET_KEY — protect it
```

> The `.env` copy contains `CYBERFORGE_SECRET_KEY`. Losing it invalidates every
> issued token (users simply sign in again); leaking it lets an attacker forge
> access tokens. Store backups accordingly.

### Restore

```bash
docker compose down
docker compose up -d postgres
docker compose exec -T postgres psql -U cyberforge -c "DROP DATABASE IF EXISTS cyberforge;"
docker compose exec -T postgres psql -U cyberforge -c "CREATE DATABASE cyberforge;"
docker compose exec -T postgres pg_restore -U cyberforge -d cyberforge < database.dump

docker run --rm -v cyberforge-minio-data:/data \
    -v "$PWD":/backup alpine sh -c "rm -rf /data/* && tar xzf /backup/minio.tar.gz -C /data"

docker compose up -d
```

Restoring a database dump taken at a *newer* schema version than the running
image will not work. Restore, then upgrade — not the reverse.

---

## Upgrades

```bash
docker compose exec -T postgres pg_dump -U cyberforge -Fc cyberforge > pre-upgrade.dump

git pull
docker compose build
docker compose up -d
docker compose logs -f backend        # watch migrations apply
curl localhost:8000/health/ready
```

Migrations run on start and the entrypoint **refuses to start the server if they
fail** — better a container that will not start than one serving against a
half-migrated schema.

### Rolling back

```bash
git checkout <previous-tag>
docker compose build && docker compose up -d
# only if the newer version applied migrations:
docker compose exec backend alembic downgrade -1
```

Test downgrades before relying on them. Not every migration has a lossless
inverse.

### Multi-replica note

The entrypoint runs migrations on every backend start. With more than one
replica that is a race. Set `CYBERFORGE_RUN_MIGRATIONS=false` and run
`alembic upgrade head` as a one-shot job before rolling the replicas.

Also run Redis in that configuration: the in-memory rate limiter is per-process,
so N workers means N× the effective limit.

---

## Background worker

By default the API runs the job worker in-process, which is right for a single
machine. Split it out when long-running jobs — image scans, snapshot exports —
should not compete with request handling for the event loop:

```bash
# .env
CYBERFORGE_JOBS_RUN_IN_API=false

docker compose --profile worker up -d
```

The worker container shares the API's environment through a YAML anchor, so the
two cannot drift apart — a worker configured differently from the API that
enqueued its jobs is a genuinely confusing failure mode.

Outside compose:

```bash
python -m app.cli worker             # long-running
python -m app.cli worker --once      # one batch, e.g. from cron
```

With more than one API replica, prefer a dedicated worker: every replica would
otherwise poll the queue. That is *correct* — claims are atomic (ADR-0037) — but
it wastes database round-trips.

---

## Kubernetes

```bash
helm install cyberforge ./deploy/helm/cyberforge \
  --namespace cyberforge --create-namespace \
  --set secretKey=$(openssl rand -hex 32) \
  --set postgresql.password=$(openssl rand -hex 16) \
  --set ingress.enabled=true \
  --set ingress.host=cyberforge.example.com
```

Without Helm, apply the rendered manifests instead — edit the two placeholder
secrets first:

```bash
kubectl create namespace cyberforge
kubectl -n cyberforge apply -f deploy/kubernetes/cyberforge.yaml
```

No administrator is created automatically:

```bash
kubectl -n cyberforge exec deploy/cyberforge-api -- \
  python -m app.cli create-admin --username admin --email admin@example.com
```

### Lab orchestration is disabled by default

**This is the thing to understand before deploying to Kubernetes.** CyberForge
creates lab containers through a Docker socket. On Kubernetes there is no
equivalent the chart can safely assume: mounting the node's socket grants
root-equivalent access to that node.

So the chart deploys the **control plane**. Engagements, findings, evidence,
reports, users, teams, quotas, webhooks, jobs and the whole API work. Starting
lab containers does not, until you opt in:

```bash
--set labOrchestration.enabled=true          # mounts the node's docker socket
--set labOrchestration.mode=tcp \
--set labOrchestration.dockerHost=tcp://docker-host:2376   # or an external engine
```

Read [SECURITY.md](SECURITY.md) first, and restrict scheduling to a dedicated
node pool. If you want labs to work out of the box, deploy on a single host with
Docker Compose (ADR-0042).

### What the chart does and does not give you

| | |
| --- | --- |
| Migrations | An init container runs `alembic upgrade head` once per rollout, before any API container starts — not from app startup, which would race across replicas. |
| Probes | Liveness on `/health/live` (process is serving). Readiness on `/health/ready` (dependencies are usable) so a pod with a broken database leaves the Service rather than restarting in a loop. |
| Resources | Memory limits, **no CPU limits** — CFS throttling on a latency-sensitive API produces tail latency that looks like a bug. |
| Hardening | Non-root, read-only root filesystem, all capabilities dropped, `RuntimeDefault` seccomp, no service-account token mounted (CyberForge never calls the Kubernetes API). |
| Optional | HPA, PodDisruptionBudget, NetworkPolicy, ServiceMonitor — all off by default. NetworkPolicy in particular is off because a cluster whose CNI does not enforce it would silently ignore the policy, giving false assurance. |
| **Bundled PostgreSQL** | **A single pod. No replication, no backup.** Fine for evaluation. Use a managed database (`postgresql.enabled=false` plus the `external` block) for anything you would be unhappy to lose. |
| Storage | `filesystem` needs a **ReadWriteMany** PVC, because the API and worker both write. No RWX StorageClass? Use `storage.backend=s3`. |

Required values fail loudly rather than defaulting: rendering without
`secretKey` errors, and so does `postgresql.enabled=false` without
`external.existingSecret`.

---

## Air-gapped installation

Nothing in CyberForge calls out to the internet at runtime. Notably, CVSS base
scores are computed locally from the vector string rather than looked up, and
`/api/v1/system/updates` is a stub that reports "no update channel configured"
rather than phoning home.

On a connected machine:

```bash
docker compose build
docker save \
  cyberforge-backend cyberforge-frontend \
  postgres:16-alpine redis:7-alpine minio/minio \
  | gzip > cyberforge-images.tar.gz

tar czf cyberforge-bundle.tar.gz \
  cyberforge-images.tar.gz docker-compose.yml .env.example docker/ plugins/ docs/
```

On the air-gapped machine:

```bash
tar xzf cyberforge-bundle.tar.gz
gunzip -c cyberforge-images.tar.gz | docker load
cp .env.example .env    # set CYBERFORGE_SECRET_KEY and the passwords
docker compose up -d
```

Turn off the two features that do reach the network, if they were enabled:

```bash
CYBERFORGE_IMAGE_SCANNING_ENABLED=false   # Trivy needs a vulnerability database
CYBERFORGE_SSO_ENABLED=false              # OIDC discovery needs the IdP
```

Webhooks still work if their receivers are inside the enclave.

---

## Monitoring

Grafana is provisioned with a Prometheus datasource, a Loki datasource and the
**CyberForge — Platform Overview** dashboard: health, host resources, backend
RSS, lab and container inventory, request rate and latency percentiles, auth
events, and live backend logs.

Alert rules in `docker/prometheus/alerts.yml`:

| Alert | Condition |
| ----- | --------- |
| `BackendDown` | Unscrapeable for 1 min |
| `DockerEngineUnavailable` | 5 min (warning — expected if disabled) |
| `HostMemoryHigh` | >90% for 10 min |
| `HostDiskCritical` | >90% for 5 min |
| `BackendMemoryGrowth` | RSS >600 MB for 30 min (normal idle is ~120 MB) |
| `HighErrorRate` | >5% 5xx for 5 min |
| `AuthenticationFailureSpike` | Sustained failed logins |
| `LabOperationFailures` | Repeated lifecycle failures |

Alertmanager is intentionally not deployed — routing alerts to email or Slack
implies infrastructure that does not exist in a local-first install. Rules still
evaluate and are visible in Prometheus and Grafana.

---

## Troubleshooting

**Backend restarts repeatedly** — `docker compose logs backend`. Usually
PostgreSQL not ready (the entrypoint waits 60s) or a failed migration.

**"Docker engine unavailable"** — `docker compose exec backend ls -l /var/run/docker.sock`.
If it is missing, the mount is absent; if permission is denied, `DOCKER_GID` is
wrong.

**Storage shows `filesystem` when you configured `s3`** — MinIO was unreachable
at startup and the service fell back (ADR-0010). Check
`docker compose logs minio` and look for `s3_unavailable_falling_back_to_filesystem`
in the backend logs.

**Labs will not start: "insufficient resources"** — check
`GET /api/v1/system/resources/availability`. Sleep or stop idle labs. The floor
is 512 MB free memory.

**High memory** — compare `cyberforge_process_memory_bytes` against the ~120 MB
baseline. Sustained growth is a leak worth investigating; a jump usually means
lab containers, which are counted separately by Docker.
