# Architecture

## Shape

```
┌──────────┐   HTTPS   ┌───────────┐   proxy   ┌──────────────┐
│ Browser  │──────────►│   nginx   │──────────►│   FastAPI    │
│  (SPA)   │◄──────────│  (static) │◄──────────│   backend    │
└──────────┘           └───────────┘           └──────┬───────┘
                                                      │
                        ┌─────────────────────────────┼─────────────────────────┐
                        │                 │           │            │            │
                        ▼                 ▼           ▼            ▼            ▼
                  ┌──────────┐     ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌──────────┐
                  │PostgreSQL│     │  Redis   │ │  MinIO   │ │  Docker  │ │ Plugins  │
                  │ REQUIRED │     │ optional │ │ optional │ │ optional │ │ optional │
                  └──────────┘     └──────────┘ └──────────┘ └──────────┘ └──────────┘
```

nginx serves the SPA *and* proxies `/api`, so the browser sees a single origin.
Cookies are first-party and CORS is irrelevant in production (ADR-0022).

**Only PostgreSQL is required.** Every other dependency has a working fallback,
because a local-first platform that refuses to start when an optional service is
down is not local-first.

| Dependency | If unavailable | Visible as |
| ---------- | -------------- | ---------- |
| PostgreSQL | Startup logs an error, `/health/ready` returns 503 | `unhealthy` |
| Redis | In-process cache and rate limiter | `degraded` |
| MinIO | Filesystem storage backend | `degraded` |
| Docker | Reads return empty, writes return 503 | `down` (not fatal) |
| Plugins | Skipped, error recorded on the row | per-plugin `error` |

---

## Backend layering

Dependencies point strictly inward. A layer may import from layers below it and
never from layers above.

```
      api/          Thin. Validate input, call a service, serialise the result.
       │            Never builds a query. Never contains a business rule.
       ▼
   services/        Domain logic, orchestration, transactions-worth of work.
       │            Depends on repositories and adapters — never on FastAPI types,
       │            which is what makes them unit-testable without HTTP.
       ▼
 repositories/      All SQL. Soft-delete scoping and permission-aware filtering
       │            live here so they cannot be forgotten at a call site.
       ▼
    models/         SQLAlchemy 2.0, fully typed.
       │
       ▼
     core/          Config, security, RBAC, errors, logging, metrics, middleware.
                    Imports nothing from the layers above it.
```

`core/` is genuinely leaf-level: it must not import `models`, `services` or `api`.
That is what keeps configuration and security usable from a script, a migration
or a test without dragging in the web framework.

### Why the repository layer exists

Three concrete properties, not architectural decoration:

1. **Soft-delete scoping is structural.** `BaseRepository._base_select()` adds
   `deleted_at IS NULL` unless `include_deleted=True` is passed explicitly. No
   caller can forget it.
2. **Sort fields are allow-listed.** `parse_sort` rejects any column outside a
   declared tuple, so a client-supplied `?sort=` can never reach `ORDER BY` with
   an arbitrary name.
3. **Services are testable against fakes.** They receive a repository, not a
   session.

---

## Request lifecycle

```
Request
  │
  ├─ RequestContextMiddleware   assign request id, bind log context, time it
  ├─ SecurityHeadersMiddleware  CSP, nosniff, frame-options, HSTS in production
  ├─ PrometheusMiddleware       count and time, labelled by *route template*
  ├─ BodySizeLimitMiddleware    reject oversized uploads before buffering
  ├─ CSRFMiddleware             double-submit check for cookie-auth requests
  ├─ RateLimitMiddleware        per-identity throttle
  ├─ CORSMiddleware             (registered last, therefore runs first)
  │
  ├─ Dependency resolution
  │     get_db              → request-scoped session (one request = one transaction)
  │     get_current_user    → decode JWT, re-check the user in the database
  │     require(Permission) → authorise, audit the denial if it fails
  │
  ├─ Endpoint → Service → Repository → Database
  │
  └─ Response, or an RFC 9457 problem document
```

Metrics label by the matched **route template** (`/api/v1/labs/{lab_id}`), not the
raw path, so cardinality stays bounded no matter how many labs exist.

### One request is one transaction

`get_db` commits when the handler returns and rolls back on any exception.
Services never manage transactions.

The one deliberate exception is security bookkeeping (ADR-0030). Failed-login
counters, lockouts, refresh-token-theft revocations and denial audit records are
written on paths that *end in an exception* — so they explicitly commit before
raising. Without that, the rollback would discard the very record that makes the
event visible, and brute-force lockout would silently never engage.

---

## Authentication

Two token types with different properties, chosen for different jobs.

**Access token** — stateless JWT, 15 minutes, carries `sub`, `role`, `scopes`,
`jti` and `typ`. `typ` is what stops a refresh token being replayed as an access
token.

**Refresh token** — opaque 256-bit random string, stored only as a SHA-256
digest, single-use, rotated on every refresh, grouped into a *family* per login.

```
login ──► family F, token A
refresh(A) ──► A consumed, token B issued (same family)
refresh(A) again ──► REUSE DETECTED
                     → entire family F revoked
                     → audit entry written and committed
                     → both attacker and legitimate holder must sign in again
```

That last property is the point: a stolen refresh token is usable at most once,
and the theft becomes visible on the legitimate user's next refresh.

**Browsers** send `X-Client-Type: web` and receive the refresh token as an
httpOnly cookie plus a readable CSRF cookie to echo in `X-CSRF-Token`. The access
token lives in memory only — never `localStorage`, which is XSS-exfiltratable.

**API clients** receive the refresh token in the response body and are CSRF-exempt,
because a request carrying `Authorization: Bearer` cannot be forged cross-site.

The SPA deduplicates concurrent refreshes. Without that, a page firing six queries
that all 401 would present the same refresh cookie six times and trip the
reuse detector — logging the user out for being efficient.

---

## Authorisation

Two independent layers (ADR-0007).

**Permissions** (`resource:action`) decide access to a *class* of resource, and
are attached to roles by a static matrix in code — not a database join, because
the matrix never changes at runtime and a join would cost a query per request.

**Ownership** decides access to a specific *instance*. `lab:update` lets you edit
your own labs; `lab:manage_all` overrides ownership.

```python
@router.post("/labs")
async def create_lab(
    payload: LabCreate,
    labs: LabServiceDep,
    user: Annotated[User, Depends(require(Permission.LAB_CREATE))],  # class access
): ...

# inside the service — instance access
labs.ensure_can_modify(lab, user)
```

A lab the caller may not see returns **404, not 403** — revealing that a private
lab exists is itself a leak.

The full matrix is published at `GET /auth/permissions` so the frontend gates its
UI from the server's rules rather than duplicating them.

---

## Adapters and graceful degradation

Every external dependency sits behind a Protocol with at least two
implementations. This is what makes "optional" real rather than aspirational.

### Docker (ADR-0008)

```python
class DockerAdapter(Protocol):
    @property
    def available(self) -> bool: ...
    async def list_containers(...) -> list[ContainerInfo]: ...
    async def create_container(spec) -> ContainerInfo: ...
```

- `DockerEngineAdapter` — docker-py, every blocking call dispatched to a thread
  pool so the event loop is never stalled.
- `NullDockerAdapter` — reads return empty collections, writes raise
  `DockerUnavailableError` → HTTP 503 with an actionable message.

Selected once at startup. Every caller has one code path, and the containers page
renders an explanatory empty state instead of an error.

### Storage (ADR-0010)

`S3StorageBackend` (MinIO) and `FilesystemStorageBackend` behind one Protocol.
If MinIO is unreachable at startup, the service logs a warning and falls back —
it does not refuse to boot.

### Cache (ADR-0010)

`RedisCache` and `InMemoryCache`. The in-memory implementation expires lazily on
read plus an opportunistic sweep, so it adds no background task. Correct for the
single-worker local-first target; the deployment guide documents the multi-worker
caveat rather than hiding it.

---

## Lab lifecycle

The state machine (`services/lab_state.py`) is pure — no I/O, no database, no
Docker — which makes every transition exhaustively unit-testable.

```
                 ┌──────────┐
                 │  DRAFT   │
                 └────┬─────┘
                start │
                      ▼
                ┌──────────────┐
         ┌──────│ PROVISIONING │
         │      └──────┬───────┘
         │             ▼
         │      ┌──────────┐  sleep   ┌───────────┐
         │      │ RUNNING  │─────────►│ SLEEPING  │
         │      │          │◄─────────│           │
         │      └────┬─────┘  resume  └─────┬─────┘
         │      stop │                 stop │
         │           ▼                      │
         │      ┌──────────┐                │
         └─────►│ STOPPING │◄───────────────┘
                └────┬─────┘
                     ▼
                ┌──────────┐  archive  ┌──────────┐
                │ STOPPED  │──────────►│ ARCHIVED │
                │          │◄──────────│          │
                └──────────┘ unarchive └──────────┘
```

`LAB_TRANSITIONS` maps `(status, action) → status`. An illegal transition raises
`InvalidStateTransitionError` → **409** with both the current state and the legal
action set, so a client can recover without a second round-trip. Every lab
response carries `allowed_actions`, and the graph itself is published at
`GET /labs/state-machine`.

### Sleep versus stop (ADR-0011)

| | Docker operation | CPU | Memory | In-container state |
| --- | --- | --- | --- | --- |
| **Sleep** | `pause` | freed | retained | **preserved** |
| **Stop** | `stop` + `rm` | freed | freed | lost (volumes kept) |

Sleep being near-instant and state-preserving is precisely what makes it useful
in a lab platform.

### Partial failure is a real outcome

`OperationResult` carries `succeeded` and `failed` per service. Three of four
containers starting is materially different from total failure, and both the API
and the UI say which one failed rather than reporting a flat success or error.

---

## Plugin system

A plugin is a directory under `CYBERFORGE_PLUGINS_DIR` containing
`cyberforge.plugin.json` and optionally a Python module exporting
`register(context)`.

```
discover ──► validate manifest ──► install (registry only) ──► enable (import code)
```

Installing does **not** execute anything. Only enabling imports the module.

**Security posture, stated plainly (ADR-0013):** plugins are trusted code. They
run in the backend process with its full privileges. There is no sandbox and the
documentation does not imply one. What *is* enforced:

- **Path confinement** — a plugin path is resolved (following symlinks) and must
  remain inside `PLUGINS_DIR`.
- **Namespaced imports** — modules load under `cyberforge_plugins.*` so a plugin
  cannot shadow an application module.
- **Route namespacing** — routers mount under `/api/v1/plugins/{slug}`, so a
  plugin cannot shadow a core route.
- **Manifest validation** — a manifest declaring a capability it does not back
  with a real declaration is rejected before any code is imported.
- **API versioning** — a mismatched major version is marked `incompatible`
  rather than loaded hopefully.

Disabling drops the loader's handle but **cannot unmount routes already mounted
on a running ASGI app**. The toggle response returns `restart_required: true`
when that applies, rather than implying the endpoints are gone.

---

## Resource monitoring (ADR-0009)

The hard constraint is low idle memory, which rules out a background sampler.

- Samples are computed **on demand** and memoised for `metrics_cache_ttl_seconds`
  (3s default), so a dashboard with several widgets plus a Prometheus scrape all
  share one measurement.
- CPU percent uses a **non-blocking delta** against the previous reading rather
  than `psutil.cpu_percent(interval=1)`, which would block a worker thread for a
  full second per request.
- `/metrics` refreshes host gauges through a scrape hook — the scrape *is* the
  trigger, so there is nothing to keep in sync.
- Historical recording is opt-in (`CYBERFORGE_RESOURCE_HISTORY_ENABLED`).

Measured result: **~120 MB idle RSS**, and an idle server runs zero periodic tasks.

The first sample after boot is a since-boot average rather than an interval
measurement. Rather than hide that, the API returns `cpu.warming_up: true` and the
dashboard says so.

### Capacity guard

Start is refused when free memory would drop below 512 MB, using *actual* free
memory rather than the sum of declared lab limits — containers rarely use their
full budget, and refusing on paper-limits alone would be needlessly restrictive.

The reserve is 15% of **available** memory, not of total (ADR-0029). Reserving a
fraction of total means a 16 GB host with 2 GB free computes a 2.4 GB reserve and
reports zero headroom, refusing everything while gigabytes sit unused.

---

## Frontend

```
main.tsx
  └─ App                     QueryClientProvider, error boundary, toaster,
      └─ RouterProvider      plugin host runtime on window.__CYBERFORGE__
          └─ RequireAuth
              └─ AppLayout   sidebar, topbar, command palette
                  └─ ErrorBoundary (keyed by route)
                      └─ Suspense → lazy page
```

**Server state** lives in TanStack Query, **UI state** in small Zustand stores
(ADR-0014). The split is strict, which is what stops cache and store drifting.

Every query key is spelled exactly once, in `lib/query-keys.ts`. Keys are
hierarchical, so `invalidateQueries({ queryKey: queryKeys.labs.all })` cascades to
every lab list, detail and snapshot query without anyone recalling key shapes.

**Design tokens** are two layers (ADR-0015): a raw palette, and semantic names
components actually use (`bg-surface`, `text-muted`, `border-subtle`). Retheming —
including by a plugin — is a token change, not a find-and-replace.

**Route-scoped error boundaries** are keyed by pathname, so a crash on one page
does not persist after navigating away.

---

## Error contract (ADR-0021)

Every error is RFC 9457 Problem Details, served as `application/problem+json`:

```json
{
  "type": "https://cyberforge.local/problems/invalid-state-transition",
  "title": "Invalid state transition",
  "status": 409,
  "detail": "Cannot 'sleep' while in state 'draft'",
  "instance": "/api/v1/labs/3f2a.../actions/sleep",
  "code": "invalid_state_transition",
  "current_state": "draft",
  "allowed_actions": ["start", "archive"]
}
```

A catch-all handler guarantees no unstructured 500 escapes, and returns the
request id so a user-reported failure correlates with a logged traceback without
leaking internals.

The frontend has exactly one error-parsing path: `ApiError`.
