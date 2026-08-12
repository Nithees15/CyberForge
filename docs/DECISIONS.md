# Decision Log

Architecture Decision Records for CyberForge. Every ambiguity encountered during
the autonomous v1 build was resolved here rather than by pausing for input.

Format: **ID · Title** → Context / Decision / Consequences.

---

## ADR-0001 · Monorepo with npm workspaces + a standalone Python package

**Context.** The brief asks for `/apps`, `/packages`, `/sdk`, `/plugins`, etc.
Node and Python have no shared workspace tool.

**Decision.** Use npm workspaces for everything JavaScript (`apps/frontend`,
`packages/*`, `sdk/typescript`) and treat `apps/backend` as an independent
PEP-621 project with its own `pyproject.toml`. `sdk/python` is a second Python
package installed into the backend in editable mode.

**Consequences.** `npm install` at the root wires all TS packages; the backend is
installed with `pip install -e apps/backend[dev]`. No cross-language build tool
(Nx/Turborepo/Bazel) is introduced — it would add startup cost and complexity
with no payoff at this size.

---

## ADR-0002 · SQLAlchemy 2.0 async ORM + Alembic, not raw SQL

**Context.** Requirement calls for migrations, normalisation, relationships,
indexes, soft deletes, audit timestamps, and SQL-injection prevention.

**Decision.** SQLAlchemy 2.0 declarative models with `Mapped[...]` annotations
(fully typed), async engine over `asyncpg`, Alembic for migrations.

**Consequences.** All queries are parameterised by construction, which satisfies
the SQL-injection requirement structurally rather than by convention. Typed
models let mypy catch schema drift.

---

## ADR-0003 · Portable column types so the test suite can run on SQLite

**Context.** PostgreSQL is the production database, but spinning up Postgres for
every unit test makes the suite slow and hard to run offline.

**Decision.** Avoid Postgres-only column types in model definitions. Use
`sa.Uuid` (generic), `sa.JSON().with_variant(JSONB, "postgresql")`, and
`sa.DateTime(timezone=True)`. IP addresses/CIDRs are stored as validated strings
rather than `INET`. Array columns are replaced by proper association tables.

**Consequences.** Tests run against `aiosqlite` in-memory with the same models;
production still gets JSONB and native UUID storage on PostgreSQL. Trade-off: no
`INET` operators server-side — validation happens in Pydantic instead.

---

## ADR-0004 · Argon2id for password hashing (not bcrypt)

**Context.** "Secure password hashing" was unspecified.

**Decision.** `argon2-cffi` with Argon2id, `time_cost=2`, `memory_cost=64 MiB`,
`parallelism=2`. A `PasswordHasher` protocol wraps it so the algorithm can be
swapped, and `needs_rehash()` is checked on every successful login to migrate
existing hashes transparently.

**Consequences.** Argon2id is the current OWASP first choice and has no 72-byte
truncation footgun. 64 MiB per hash is a deliberate cap so concurrent logins
don't blow the idle-memory budget.

---

## ADR-0005 · Rotating refresh tokens, hashed at rest, with family revocation

**Context.** "Refresh tokens" left the reuse/rotation policy open.

**Decision.** Access tokens are stateless JWTs (15 min). Refresh tokens are
opaque 256-bit random strings, stored only as SHA-256 digests, single-use, and
rotated on every refresh. Each token carries a `family_id`; presenting an
already-used token revokes the entire family (theft detection).

**Consequences.** Stolen refresh tokens are usable at most once and the theft is
detected on the legitimate user's next refresh. Requires a DB round-trip per
refresh — acceptable at 15-minute intervals.

---

## ADR-0006 · Refresh token in an httpOnly cookie + double-submit CSRF

**Context.** Storing refresh tokens in `localStorage` is XSS-exfiltratable;
cookies are CSRF-exposed.

**Decision.** Refresh token → `httpOnly`, `SameSite=Lax`, path-scoped cookie.
Access token → memory only in the SPA, never persisted. CSRF → double-submit
token in a readable cookie, echoed in `X-CSRF-Token`, enforced by middleware on
all unsafe methods for cookie-authenticated requests. Pure `Authorization: Bearer`
API clients are exempt (they cannot be CSRF'd) and may pass the refresh token in
the request body instead.

**Consequences.** Browser sessions survive reloads without exposing tokens to
JavaScript. Non-browser clients keep a simple bearer flow.

---

## ADR-0007 · RBAC = roles → permissions, evaluated in a dependency

**Context.** Five roles were named (Administrator, Researcher, Student,
Instructor, Guest) but not their capabilities.

**Decision.** A static `PERMISSIONS` registry of `resource:action` strings and a
`ROLE_PERMISSIONS` matrix mapping each role to its grants. Endpoints declare
`Depends(require_permission(Permission.LAB_CREATE))`. Ownership checks are a
separate layer: a permission grants *class* access, ownership grants *instance*
access, and `*:manage_all` overrides ownership.

**Consequences.** Adding a role is a data change, not a code change. The matrix
is exported at `/api/v1/auth/permissions` so the frontend can hide unavailable
actions without hardcoding the rules.

---

## ADR-0008 · Docker access via an adapter with a null implementation

**Context.** Docker may be absent, or the socket may not be mounted. The app must
still boot and the UI must still render.

**Decision.** `DockerAdapter` protocol with two implementations: `DockerEngineAdapter`
(docker-py, all blocking calls dispatched to a thread pool) and `NullDockerAdapter`
(returns empty collections, reports `available=false`, raises a typed
`DockerUnavailableError` on mutations). Selection happens once at startup.

**Consequences.** Every Docker-dependent endpoint degrades to a well-defined
"unavailable" state instead of a 500. The frontend renders an explicit empty
state. Tests inject a fake adapter with no Docker present.

---

## ADR-0009 · On-demand resource sampling, no background poller by default

**Context.** "Memory usage while idle should stay as low as possible" conflicts
with a metrics collector on a timer.

**Decision.** The resource monitor computes samples on request and caches them
for `METRICS_CACHE_TTL_SECONDS` (default 3s). CPU percent uses a non-blocking
delta against the previous sample rather than `interval=1`. Historical recording
is opt-in via `CYBERFORGE_RESOURCE_HISTORY_ENABLED=false`.

**Consequences.** An idle backend runs zero periodic tasks. Cost: the very first
CPU reading after boot is a system-average rather than an interval measurement;
this is documented in the API response via a `warming_up` flag.

---

## ADR-0010 · Redis and MinIO are optional at runtime

**Context.** Requiring every service to be up makes local development brittle and
raises the idle footprint.

**Decision.** Redis-backed cache and rate limiter fall back to an in-process
implementation when Redis is unreachable (`CYBERFORGE_REDIS_OPTIONAL=true`).
Object storage has an `S3StorageBackend` and a `FilesystemStorageBackend` behind
one `StorageBackend` protocol.

**Consequences.** `uvicorn app.main:app` works with only PostgreSQL running.
In-memory rate limiting is per-process, which is correct for the single-worker
local-first deployment target but is documented as a limitation for multi-worker
deployments.

---

## ADR-0011 · Sleep/resume implemented as container pause/unpause

**Context.** "Sleep lab" and "Resume lab" are CyberForge concepts with no direct
Docker equivalent.

**Decision.** *Sleep* = `docker pause` every container in the lab, freeing CPU
while retaining RAM contents and network state; lab status → `SLEEPING`.
*Resume* = `docker unpause`. *Stop* = `docker stop`, which frees RAM entirely;
lab status → `STOPPED`. The distinction is surfaced in the UI as "sleep frees
CPU, stop frees RAM".

**Consequences.** Sleep is near-instant and preserves in-lab state, which is the
useful property for a lab platform. Documented in the lab lifecycle guide.

---

## ADR-0012 · Lab state machine is enforced server-side

**Context.** Eleven lifecycle verbs (start/stop/sleep/resume/archive/...) can
produce nonsensical transitions.

**Decision.** An explicit `LAB_TRANSITIONS` map defines legal
`(from_status, action) → to_status` edges. Illegal transitions raise
`InvalidStateTransitionError` → HTTP 409 with both the current and the allowed
actions in the payload. The allowed-action set ships with every lab response so
the UI can disable buttons rather than guess.

**Consequences.** No invalid state is reachable through the API regardless of
client behaviour.

---

## ADR-0013 · Plugin system: manifest-driven, filesystem-scoped, no network install

**Context.** "Plugins should load dynamically", marketplace is a placeholder.

**Decision.** A plugin is a directory under `/plugins` containing
`cyberforge.plugin.json` (manifest) and an optional Python module exposing
`register(context)`. The loader validates the manifest against a Pydantic schema,
resolves declared capabilities (routes, widgets, themes, lab templates, monitors,
auth providers), and mounts backend routers under `/api/v1/plugins/{slug}`.
Loading is **opt-in per plugin** via the database `enabled` flag. Paths are
resolved and confined to `PLUGINS_DIR`; symlink escapes are rejected.

**Consequences.** Plugins are trusted code by design (this is a local-first
single-operator tool) — the docs say so explicitly rather than implying a
sandbox that does not exist. The marketplace installs from a local directory or
an uploaded archive only; no remote repository is contacted.

---

## ADR-0014 · Frontend state: TanStack Query for server state, Zustand for UI state

**Context.** React Query was mandated; client-side UI state was not addressed.

**Decision.** All server data flows through TanStack Query v5 with a typed API
client and a centralised `queryKeys` factory. Purely local UI state (sidebar
collapse, theme, command palette open, toast queue) lives in small Zustand
stores. No Redux.

**Consequences.** Cache invalidation is centralised and consistent; there is
exactly one place where a query key is spelled.

---

## ADR-0015 · Tailwind CSS v4 with CSS-variable design tokens

**Context.** "Modern dark interface" with no design system specified.

**Decision.** Tailwind v4 via `@tailwindcss/vite` (no `tailwind.config.js`
needed), with a semantic token layer defined as CSS custom properties in
`@theme`. Dark is the default; a light theme is provided by overriding the same
tokens under `[data-theme="light"]`.

**Consequences.** Components reference semantic names (`bg-surface`,
`text-muted`, `border-subtle`) rather than raw palette values, so retheming is a
single-file change — which is also what plugin-provided themes hook into.

---

## ADR-0016 · Soft deletes everywhere user data can be recovered

**Context.** "Soft deletes where appropriate" left "appropriate" undefined.

**Decision.** Soft delete (`deleted_at`) applies to Users, Labs, Snapshots,
Networks, Reports, Plugins, and Lab Templates. Hard delete applies to
RefreshTokens (must actually vanish), AuditLogs (append-only, never deleted),
Notifications, and ResourceSamples. Default query scope excludes soft-deleted
rows; `include_deleted=true` requires an admin-level permission.

**Consequences.** Accidental lab deletion is recoverable; the audit trail cannot
be tampered with through the API.

---

## ADR-0017 · Audit logging is a service, invoked explicitly, never a decorator

**Context.** Audit logging could be automatic middleware or explicit calls.

**Decision.** Explicit `audit.record(...)` calls inside service methods, wrapped
in the same transaction as the mutation. HTTP-level access logging is separate
and handled by structured request logging middleware.

**Consequences.** Audit entries carry real domain meaning (`lab.snapshot.restored`
with the snapshot id) rather than `POST /api/v1/labs/{id}/restore`. Cost:
discipline is required to not forget a call — mitigated by keeping mutations
confined to the service layer.

---

## ADR-0018 · AI is an interface package with zero implementations

**Context.** The brief forbids any AI implementation but requires future
pluggability.

**Decision.** `app/services/ai/` defines Protocols only —
`LLMProvider`, `EmbeddingProvider`, `VectorStore`, `DocumentIngestor`,
`AgentRunner`, `TranscriptionProvider`, `VisionProvider` — plus a
`NullAIProvider` registry that reports `enabled=false`. `GET /api/v1/ai/status`
returns capability discovery. No AI dependency is declared anywhere; no model is
downloaded; no request is made.

**Consequences.** Adding Ollama later means writing one class and registering it.
No existing call site changes.

---

## ADR-0019 · Reports rendered from one intermediate document model

**Context.** Markdown, HTML and JSON outputs of the same report.

**Decision.** Report generation builds a `ReportDocument` (typed sections), then
three pure renderers serialise it. HTML uses a self-contained Jinja2 template
with inlined CSS so an exported report opens correctly with no network access.

**Consequences.** Adding PDF later is one more renderer. The three formats can
never drift in content.

---

## ADR-0020 · API versioning under `/api/v1` from day one

**Decision.** All routes live under `/api/v1`. The OpenAPI schema is served at
`/api/v1/openapi.json` with Swagger UI at `/docs` and ReDoc at `/redoc`, both
disabled automatically when `CYBERFORGE_ENV=production` unless explicitly
re-enabled.

---

## ADR-0021 · Errors use RFC 9457 Problem Details

**Context.** Consistent error contract was implied but unspecified.

**Decision.** Every error response is
`{type, title, status, detail, instance, code, errors?}` with
`application/problem+json`. A single `AppError` hierarchy maps to status codes,
and a catch-all handler guarantees no unstructured 500 ever escapes.

**Consequences.** The frontend has exactly one error-parsing path.

---

## ADR-0022 · Frontend served by nginx in production, Vite dev server in development

**Decision.** The `frontend` compose service builds a static bundle and serves it
via nginx, which also reverse-proxies `/api` and `/metrics` to the backend. This
makes the browser see a single origin, so cookies are first-party and CORS is
irrelevant in production. Development uses the Vite dev server with a proxy
configured identically.

---

## ADR-0023 · Container shell access is scaffolded, not exposed over WebSocket in v1

**Context.** "Shell access" implies an interactive TTY, which requires a
WebSocket exec bridge and is a significant remote-code-execution surface.

**Decision.** v1 implements non-interactive `POST /containers/{id}/exec` (single
command, captured output, admin-only, audited, disabled by default via
`exec_enabled`) and defines the WebSocket attach contract in the docs and the
adapter protocol. Interactive TTY streaming is deferred to v1.1.

**Consequences.** The dangerous capability is not half-built. The UI shows a
command-output console with an explicit "interactive shell coming in v1.1" note
rather than a broken terminal.

---

## ADR-0024 · Network manager operates on Docker networks, firewall rules are declarative

**Decision.** Virtual networks map 1:1 to Docker bridge/internal networks with
CyberForge labels. Firewall rules are stored declaratively in PostgreSQL and
rendered into an effective ruleset; v1 enforces isolation using Docker's own
`internal` flag and network segmentation rather than shelling out to `iptables`,
which is not portable to Docker Desktop on Windows/macOS.

**Consequences.** Isolation guarantees are real and portable. Per-port rules are
persisted and surfaced but marked `enforcement: advisory` in v1.

---

## ADR-0025 · Single uvicorn worker by default

**Context.** Low idle RAM is a hard requirement.

**Decision.** One worker, no `--reload` in the container image, lazy imports for
heavyweight optional dependencies (`docker`, `minio`, `psutil` collectors are
imported at first use). Multi-worker is documented for deployments that need it,
with the in-memory rate-limiter caveat called out.

**Consequences.** Measured idle backend RSS stays in the ~90–130 MB range rather
than multiplying per worker.

---

## ADR-0026 · Seeded demo content is opt-in

**Decision.** First boot creates roles, permissions, the bootstrap admin, and the
built-in lab templates — these are structural. Example labs and activity are
created only by `python -m app.cli seed --demo`.

**Consequences.** A fresh install is clean; a demo install is one command away.

---

## ADR-0027 · Timestamps normalised to UTC by a type decorator

**Context.** `DateTime(timezone=True)` round-trips correctly on PostgreSQL but
returns a *naive* datetime on SQLite, which has no timezone concept. Comparing
the two raises `TypeError: can't compare offset-naive and offset-aware
datetimes` at the point of comparison, far from the cause. This surfaced when
the API test suite (which runs on SQLite, ADR-0003) started failing inside
lifecycle code that compares stored timestamps against `utcnow()`.

**Decision.** All timestamp columns use a `UtcDateTime(TypeDecorator)` that
coerces to UTC on write and attaches UTC on read.

**Consequences.** Every datetime leaving the ORM is timezone-aware on every
dialect. Emitted DDL is unchanged (verified: `alembic check` reports no drift),
so no migration was required. This is what actually makes ADR-0003's portable
test story hold.

---

## ADR-0028 · Special-use email domains are permitted

**Context.** `email-validator` — and therefore Pydantic's `EmailStr` — rejects
reserved TLDs such as `.local`, `.internal` and `.lan`. That made CyberForge's
own documented bootstrap administrator, `admin@cyberforge.local`, an invalid
address: creating a user with it through the API returned 422.

**Decision.** A custom `EmailAddress` type removes `local`, `internal`, `lan`,
`home`, `corp` and `test` from the library's special-use denylist, and disables
deliverability checking entirely.

**Consequences.** Addresses on an isolated lab network validate, which is the
correct behaviour for a local-first platform. No DNS lookup is ever performed to
validate a form field — a local-first tool must not make network calls for that.
Trade-off: a genuine typo in a public domain is not caught, which is the right
side to err on here.

---

## ADR-0029 · Memory reserve is a fraction of *available*, not *total*, memory

**Context.** The start-capacity guard reserved 15% of **total** physical memory.
On a 16 GB workstation with 2.2 GB free, the reserve (2.4 GB) exceeded what was
actually available, so the platform reported *zero* headroom and refused to start
any lab — despite gigabytes being free. The bug was found by the lifecycle API
tests, which failed with `insufficient_resources` on a perfectly capable machine.

**Decision.** Reserve 15% of **currently available** memory, and keep the
absolute 512 MB floor as the real guard.

**Consequences.** The reserve stays proportionate on a busy host. The absolute
floor is what prevents the platform from driving a machine into swap.

---

## ADR-0030 · Security bookkeeping is committed before its exception is raised

**Context.** Failed-login counters, account lockouts, refresh-token-theft
revocations and authorisation-denial audit records are all written on code paths
that end by raising. The request-scoped session rolls back on *any* exception, so
every one of those writes was being silently discarded: brute-force lockout never
engaged, and token theft was detected but not contained.

**Decision.** Those paths call an explicit `_persist_and_raise(...)` (or an
explicit `session.commit()` in the permission dependency) before raising.

**Consequences.** Security state survives the failure it records. The commit is
deliberate and commented at every site, because an unexplained mid-request commit
would otherwise look like a mistake. Verified by
`test_reusing_a_refresh_token_revokes_the_whole_family`, which fails without it.

---

## ADR-0031 · Comma-separated list settings need `NoDecode`

**Context.** pydantic-settings JSON-decodes complex-typed values read from a
dotenv file *before* field validators run. `CYBERFORGE_CORS_ORIGINS=http://a,http://b`
— the exact form shipped in `.env.example` — therefore raised a `SettingsError`
at import time. The documented `cp .env.example .env` flow could not boot.

**Decision.** List-valued settings are annotated `Annotated[list[str], NoDecode]`
so the CSV-splitting `mode="before"` validator receives the raw string.

**Consequences.** Both `a,b,c` and JSON-array forms are accepted. Caught by the
test suite the first time it loaded a real `.env`.

---

## ADR-0032 · Observability is an opt-in compose profile

**Context.** Prometheus, Grafana, Loki and Promtail together add roughly 400 MB
of resident memory — a significant fraction of what a laptop can give to labs,
and in direct tension with the low-idle-footprint requirement.

**Decision.** The monitoring services sit behind a `monitoring` compose profile.
`docker compose up -d` starts the platform; `docker compose --profile monitoring
up -d` adds observability.

**Consequences.** The default experience stays lean, and metrics are still
exposed on `/metrics` regardless — anyone with an existing Prometheus can scrape
CyberForge without running the bundled stack.

---

## ADR-0033 · Published ports on an internal network are refused, not silently dropped

**Context.** Docker accepts a port mapping on a container attached only to an
`internal` network and then never routes it. Verified empirically against a real
engine: a lab whose service published `8080:80` on an internal network started
successfully, reported `running`, and the port was unreachable from the host. A
routed network with the identical configuration returned HTTP 200.

This is the worst class of bug for a lab platform — the platform reports success
and the user concludes their own lab image is broken.

**Decision.** Labs carry an explicit `networks_spec` describing each network's
isolation. Isolated is the default, because that is the right posture for a
security lab. When a service on an isolated network publishes a host port,
`start` fails with `isolated_network_publishes_port` and a message naming both
fixes: declare the network routed, or drop the host port.

**Consequences.** A configuration that could never have worked fails at start
time with an explanation instead of at debugging time with no signal. Labs that
genuinely need host exposure declare it, which also makes the exposure visible
in the lab definition rather than implicit.

---

## ADR-0034 · Secrets that must be recoverable are encrypted, not hashed

**Context.** A TOTP shared secret has to be readable to generate a comparison
code; an OIDC client secret has to be readable to complete a token exchange.
Hashing is not available for either. Storing them in plaintext means a database
dump alone lets an attacker mint valid second factors.

**Decision.** `app.core.crypto.SecretBox` encrypts them with AES-256-GCM. The
key is derived from `CYBERFORGE_SECRET_KEY` through HKDF with a distinct `info`
label per purpose, so the encryption key is not the JWT signing key and a
ciphertext written for one purpose cannot be decrypted as another. Ciphertexts
carry a `v1:` scheme prefix so the construction can change unambiguously.

**Consequences.** A database dump is no longer sufficient to forge second
factors. Rotating `CYBERFORGE_SECRET_KEY` makes existing ciphertexts unreadable
— documented as a rotation procedure in `docs/SECURITY.md` rather than left as a
surprise. GCM's authentication means a tampered value fails loudly instead of
decrypting to garbage.

---

## ADR-0035 · MFA enrolment is two-phase, and codes cannot be replayed

**Context.** A single-step enrolment that activates the moment a secret is
generated locks out any user who mis-scans the QR code. Separately, a TOTP code
is valid for its whole 30-second step, so a code captured in transit works again
inside that window.

**Decision.** Enrolment creates an *unconfirmed* method that satisfies no
challenge; it activates only once the user submits a working code. The last
accepted counter is stored per method and re-use of that counter is rejected.
Recovery codes are hashed, single-use, and their use is logged at `warning`.

**Consequences.** Beginning enrolment cannot weaken an account, and a lost
authenticator during enrolment costs nothing. Replay inside a time step is
closed. An abandoned enrolment can be restarted, which replaces the unconfirmed
method rather than erroring.

---

## ADR-0036 · Break-glass accounts are exempt from MFA policy

**Context.** Enforcing MFA globally creates a new way to lose access to the
platform entirely: a misconfigured identity provider, a lost phone with no
recovery codes left, or a clock-skewed server locks every operator out at once.

**Decision.** Accounts flagged `is_break_glass` are exempt from MFA policy
(though not from MFA if they have enrolled voluntarily). Their existence is
deliberate and their use is audited.

**Consequences.** A recovery path always exists. The exemption is a real
weakening, so it is narrow — a single boolean on specific accounts, visible in
the user list, and every sign-in through such an account is in the audit trail.

---

## ADR-0037 · The job queue is PostgreSQL, not a broker

**Context.** Background work — auto-sleep, retention, webhook delivery, image
scanning — needs a queue. Celery or RQ would mean Redis becomes a hard
dependency, when today Redis is optional and degrades to an in-process cache
(ADR-0010). The background system would be the *only* thing forcing it.

**Decision.** Jobs live in a PostgreSQL table. Workers claim with
`SELECT ... FOR UPDATE SKIP LOCKED`, which gives correct multi-worker claiming
without a broker. Leases let a crashed worker's jobs be reclaimed; a dedupe key
collapses duplicate work; exhausted jobs land in a `dead` state rather than
retrying forever.

**Consequences.** PostgreSQL remains the only hard dependency. Throughput is
bounded by database round-trips, which is far above what a single-host lab
platform generates. On SQLite (the test suite) `SKIP LOCKED` is unavailable and
the claim degrades to an ordered select — correct for one worker, which is all
the tests use.

---

## ADR-0038 · Handlers must be idempotent; the queue guarantees at-least-once

**Context.** Exactly-once delivery is not achievable without distributed
transactions between the queue and whatever the handler touches (Docker, object
storage, an HTTP receiver). Pretending otherwise produces bugs that only appear
after a crash.

**Decision.** At-least-once delivery is the contract, and every handler is
written to be safely repeatable: snapshots are idempotent through their name,
auto-sleep re-checks the idle threshold, retention deletes by predicate, webhook
delivery is the receiver's problem to deduplicate via the delivery id.

**Consequences.** A worker that dies mid-job causes a repeat, not a loss. Each
new handler carries the same obligation, stated at the top of `job_handlers.py`.

---

## ADR-0039 · Audit entries are hash-chained

**Context.** An append-only audit table is only as trustworthy as the database.
An attacker with write access can delete the record of their own actions, and
nothing about the remaining rows reveals it.

**Decision.** Each entry stores a sequence number, a hash of its own content
plus its predecessor's hash, and that predecessor hash. `GET /audit/verify`
recomputes the chain and reports the first break.

**Consequences.** Modifying or deleting an entry is *detectable*. It is not
prevented — an attacker who rewrites the whole chain leaves it consistent, so
the documentation says plainly that off-host export is what provides tamper
*resistance*. The cost is three columns and one hash per write.

---

## ADR-0040 · Custom roles add permissions; they never remove them

**Context.** Deployments want roles the five built-ins do not cover. But the
permission matrix must stay knowable without a database round-trip (ADR-0007),
and a role system where grants can be negative makes "what can this user do?"
answerable only by evaluating every rule in order.

**Decision.** A user's effective permissions are the union of their built-in
role and every active custom-role grant. Custom roles are purely additive.
Grants may carry an expiry, which supports just-in-time elevation with a
recorded reason.

**Consequences.** Effective permissions are a set union — order-independent and
trivial to explain. Restricting a user below their built-in role means changing
that role, which is the honest way to express it. Unknown permission strings are
ignored at resolution time (so removing a permission from the code cannot break
sign-in) but rejected at write time (so a typo cannot silently create a role
that grants nothing).

---

## ADR-0041 · Quotas resolve user → team → global, per field

**Context.** Limits need to be settable per user and per team without either
scope silently overriding an unrelated limit in the other.

**Decision.** Each field resolves independently: a user override wins, then the
team's value, then the global default. `0` means unlimited, not zero. The
response reports which scope each limit came from, so a user can see *why* their
ceiling is what it is.

**Consequences.** Setting one user override does not pin the others to that
scope. Multi-team users resolve against their **oldest** membership: picking the
most permissive team would let anyone raise their own ceiling by joining a
generous one.

---

## ADR-0042 · Kubernetes deploys the control plane; lab orchestration is opt-in

**Context.** CyberForge creates lab containers through a Docker socket. On
Kubernetes there is no equivalent the API can safely assume: mounting the node's
socket grants root-equivalent access to that node, and doing it by default would
be indefensible in a chart people install with one command.

**Decision.** The chart ships with `labOrchestration.enabled=false`. Everything
that does not need a container runtime — engagements, findings, evidence,
reports, users, teams, quotas, webhooks, the whole API — works. Enabling lab
orchestration is an explicit choice, and the chart's NOTES restate the exposure.

**Consequences.** A Helm install is safe by default and useful immediately for
the assessment-management half of the product. Running labs on Kubernetes
requires a deliberate decision and, realistically, a dedicated node pool. The
single-host Docker Compose deployment remains the path where labs work
out of the box.

---

## ADR-0043 · Migrations render custom types as their SQL equivalent

**Context.** `UtcDateTime` (ADR-0027) is a `TypeDecorator` whose only behaviour
is Python-side normalisation. Alembic autogenerate rendered it as
`app.db.base.UtcDateTime(...)`, making every migration import application code —
so a revision written today would break the moment that class moved.

**Decision.** `alembic/env.py` supplies a `render_item` hook that emits
`sa.DateTime(timezone=True)` instead, which is exactly the type's `impl` and
produces identical DDL.

**Consequences.** Migrations depend only on SQLAlchemy, so old revisions keep
applying after the application is refactored around them. The hook is registered
for both online and offline modes, so generated SQL scripts match.

---

## ADR-0044 - Commit before the response is sent, not in dependency teardown

**Context.** `get_db` yields a session and commits in its exit code. FastAPI runs
that exit code outside the endpoint call, and all six middlewares are
`BaseHTTPMiddleware`, which turns the inner response into a stream pumped between
tasks. The response could be delivered in full while the commit was still
pending. A client that created a resource and immediately used it received `404`
- measured at 15 of 25 attempts against a running stack. A crash in the same gap
discarded an already-acknowledged write.

The hermetic suite could not see this. `ASGITransport` awaits the whole
application call, teardown included, before returning a response, so in-process
every write is committed before the test observes it. The defect lives in the gap
between "the framework finished" and "the client received bytes", and that gap
does not exist in-process.

**Decision.** `get_db` publishes its session on the request scope, and a pure-ASGI
`UnitOfWorkMiddleware` - registered innermost - commits on `http.response.start`.
The status line does not leave until the transaction is durable. Responses with
status >= 400 are not committed: the dependency rolls those back, and the paths
that must persist before raising (ADR-0030) already commit explicitly. The
teardown commit remains as a backstop for non-HTTP callers.

Pure ASGI rather than `BaseHTTPMiddleware` because the fix requires wrapping
`send`, which the base class does not expose - and wrapping `send` is the only
place that provably precedes the client.

**Consequences.** Read-your-own-write holds for every endpoint. Measured after the
change: 0 of 25, repeatedly. The unused `db_session` wrapper in `deps.py` was
removed - it bypassed the scope registration, so anything adopting it would have
silently reverted to the old behaviour. `tests/api/test_unit_of_work.py` pins the
ordering directly rather than trying to race it, because a timing test that
passes on a fast machine proves nothing.

---

## ADR-0045 - Audit sequence allocation takes an advisory lock

**Context.** Allocating an entry's sequence number read the current head with a
plain `SELECT`, which takes no lock. The original docstring claimed "PostgreSQL
serialises the SELECT within the transaction, and a duplicate would surface as a
verification gap rather than silent corruption". Neither half held. Under
`READ COMMITTED` two overlapping writers both read head *N* and both wrote
*N + 1*, and the result was not a gap - `verify_chain` reported that an entry
"has been modified or removed", which is an accusation of tampering. A live trial
produced 13 collisions in under a minute of ordinary use.

An integrity signal that fires under normal load is worse than none: it trains
the operator to dismiss the one alert that is supposed to mean something.

**Decision.** Allocation takes a transaction-scoped PostgreSQL advisory lock
(`pg_advisory_xact_lock`) before reading the head. It is released automatically on
commit or rollback, so a crash cannot strand it. SQLite - the test database - has
no advisory locks and no concurrent writers, and is skipped, following the
dialect check already used for `FOR UPDATE SKIP LOCKED` in the job queue.

Separately, `verify_chain` now detects duplicated sequences and reports them as a
fork from concurrent writers, explicitly not as evidence of tampering. Diagnosis
should name the actual condition.

**Consequences.** The workload that produced 13 collisions now produces none.
Allocation serialises across writers, which is a real cost under heavy concurrent
audit volume - acceptable, because an audit chain whose ordering is not
guaranteed is not a chain. A unique constraint on `sequence` would turn any future
regression into a loud failure rather than a silent fork; it is not added here
only because the migration would fail on databases already carrying duplicates.

---

## ADR-0046 - A lab may declare its objective and grade its own answer

**Context.** A lab could be started and reached, but nothing in the platform
recorded what it was *for* or whether the person running it had finished. That
left the exercise in the surrounding documentation, where it drifted from the
lab, and left "am I done?" as a judgement the learner had to make unaided.

The obvious place to put an answer key is the lab or template spec. Both are
returned verbatim: `to_detail_dict` emits `config` as-is and the lab's owner can
edit their own lab. A flag stored there is a flag the learner can read.

**Decision.** Two optional keys in `Lab.config`: `brief_markdown` (prose) and
`success_check` (one of `http`, `tcp`, `flag`, `container`). `POST /labs/{id}/verify`
evaluates the check and returns a **three-way** verdict - passed, failed, or
`unverifiable`.

The third state is the load-bearing one. A missing or malformed check is an
authoring mistake, and reporting it as a failure tells the learner they got
something wrong that was never actually asked. It is reported as neither.

HTTP and TCP checks run **inside** the lab, via `exec_command` on a container the
lab already owns, so an isolated lab is still gradeable and no probe originates
from the API process. Flag comparison uses `compare_digest` and the failure
message never contains the expected value.

This is deliberately *not* a CTF flag system. `success_check` reads a value the
learner can already see - it answers "have you got there yet", not "prove it".
Secret-bearing flags need a separate entity with a hashed value and a submission
record, which is a different change.

**Consequences.** A template can ship a complete exercise. `success_check` is
validated at authoring time by a model validator, so an incoherent check (an
`http` check with no port) fails when it is written rather than when a learner
runs it. Verification is a mutation, not a query, so it never fires on a
background refetch.

---

## ADR-0047 - Templates carry ATT&CK technique **ids**, never names

**Context.** Mapping content to MITRE ATT&CK is the ordinary way to answer "what
does this platform actually cover". The mapping can be stored as technique names
or as technique ids.

**Decision.** Ids only (`T1190`, `T1059.004`), enforced by a regex at the schema
boundary so a name is rejected rather than silently stored.

Technique **names change between ATT&CK releases and ids do not**. A corpus keyed
on names quietly stops matching after an upstream rename, and the failure mode is
a coverage report that under-counts without erroring.

Filtering compares a **quoted token** (`'%"T1190"%'`) against the JSON column
rather than a bare substring, which is portable across PostgreSQL and SQLite and,
more importantly, makes `T119` not match `T1190`. A prefix match here would
overstate coverage, which is the one thing a coverage report must not do.

**Consequences.** `GET /labs/templates/attack-coverage` reports the technique
distribution *and* `templates_tagged` against `template_count`. The gap is
published deliberately: a coverage number without a denominator is marketing.
Rendering an id as a human-readable name needs an ATT&CK data file, which is a
later change and does not affect what is stored.

---

## ADR-0048 - Volume capture is opt-in twice, and refuses rather than truncates

**Context.** Snapshots captured the lab definition only, and said so. Capturing
volume contents was the obvious next step, but it changes what a snapshot *is*:
from a description of a lab into a copy of whatever that lab wrote to disk. A
lab volume can hold credentials harvested during an exercise.

**Decision.** Two independent gates. `snapshot_volume_capture_enabled` is the
operator's decision and defaults to off; `include_volume_data` on the request is
the individual snapshot's, and also defaults to off. Enabling the setting changes
nothing about what an ordinary snapshot does.

Three refusals rather than three degradations:

* a **stopped lab** is refused, because Docker reads a path only through a
  container - silently producing a definition-only snapshot the caller believes
  holds their data is the exact failure this feature exists to avoid;
* a volume **over the size limit** is refused mid-stream, because a truncated tar
  restores as silent data loss;
* **bind and tmpfs** mounts are skipped - a bind lives on the host and is not the
  lab's to copy, and a tmpfs is by definition not meant to survive.

Restore cannot write the data when it is asked for: a restore runs against a
stopped lab, where no container exists. The archives are staged on
`Lab.config["pending_volume_restore"]` and the **next start** unpacks them between
`create_container` and `start_container` - after the filesystem exists, before any
process can read it. Staging is consumed by the first fully successful start, or
every later start would silently revert work done since.

The archive is written to the mount's **parent**: a Docker archive of
`/var/lib/data` contains a `data/` member, so unpacking at `/var/lib/data` would
produce `/var/lib/data/data`.

**Consequences.** `get_archive` and `put_archive` join the adapter Protocol,
`engine.py` and `null.py` together, per ADR-0008. The null adapter raises rather
than returning an empty archive, which would be indistinguishable from a volume
that genuinely holds nothing. Hard-deleting a snapshot removes the volume
archives as well as the manifest; deleting only the manifest would orphan the
largest objects the service writes. `captures_volume_data` appears on the
snapshot **summary**, not just the detail, because restoring is irreversible
enough that it should not require opening each one to find out.

Filesystem layers are still never captured, in either mode.

---

## ADR-0049 - The brief renderer is hand-written, and produces no HTML

**Context.** A lab brief is Markdown and has to render. The repo's standing rule
is to avoid a dependency when a cheap *correct* substitute exists, and to accept
one when there is not - a sparkline is 40 lines of SVG, a VT100 emulator is not.

A brief can arrive in an imported `.cyberforge.json` written by someone else, so
it is untrusted input.

**Decision.** A ~250-line renderer covering headings, paragraphs, lists, fenced
code, blockquotes, rules, and inline code/bold/italic/links. Unsupported syntax
renders as its literal text - visible, never silently dropped.

Every node is a React element built from escaped text. There is **no HTML sink**:
`dangerouslySetInnerHTML` is not used anywhere in it, so `<img onerror=...>` in a
brief renders as those literal characters rather than as an element. Link targets
are additionally scheme-checked, because `javascript:` in an `href` is script
execution that escaping alone does not prevent; a refused link keeps its label so
a blocked link does not read as a broken page.

A brief is short structured prose, not a document format. Full CommonMark - tables,
reference links, nested block structures, HTML passthrough - is not what a lab
objective needs, and HTML passthrough is precisely what must not exist here.

**Consequences.** No Markdown dependency, and no sanitiser dependency either,
since there is nothing to sanitise. If briefs later need tables, that is a
bounded addition to the block parser rather than a reason to reach for a library
whose default behaviour is to emit HTML.

---

## ADR-0050 - A probe must not depend on what tools an image happens to have

**Context.** Verification runs its HTTP and TCP checks from inside the lab, via
`exec` on a container the lab already owns (ADR-0046). The first implementation
assumed the prober had `curl` or `wget`, and `nc`.

The catalog's own `player/kali` box has **none of the three**.
`kalilinux/kali-rolling` is a deliberately minimal base. Both checks failed
against the very image shipped to be the attacker side of an exercise, and both
failed *dishonestly*:

* the HTTP check reported `GET http://dvwa:80/login.php returned no response`,
  blaming the target for a request that was never sent;
* the TCP check was worse. `nc -z … && echo open || echo closed` takes the `||`
  branch when `nc` does not exist, so it reported the port **closed** — not an
  ambiguous result but a wrong one, indistinguishable from a genuine refusal.

Found by running a catalog lab end to end. No hermetic test could have found it:
the fake adapter answers whatever the fake decides, and the bug lives entirely in
what a real image contains.

**Decision.** Each probe tries every plausible tool and, when none is present,
says so.

HTTP: `curl`, then `wget`, then bash's `/dev/tcp`. TCP: `nc`, then `/dev/tcp`.
Bash covers the Debian-derived images that ship no fetch tool, which is the case
that failed. When nothing is available the script emits
`CYBERFORGE_NO_PROBE_CLIENT` and the result is **unverifiable** — the platform
could not take the measurement, which is exactly the state ADR-0046 introduced
that third verdict for.

Every variable reaches the shell `shlex.quote`d and positional, never spliced
into script text. Interpolating the path into bash's `printf` meant a path
containing a double quote closed the string and the remainder ran as commands.

**Consequences.** Three shell branches to keep working, each verified against a
real image — `alpine:3.20` for busybox `wget`/`nc`, `kalilinux/kali-rolling` for
the bash fallback, `curlimages/curl` for `curl` — before being pinned as tests.
Two details only a live run could have surfaced, both now regression-tested:
busybox `wget -S` **indents** its headers, so an anchored status pattern matched
nothing; and `-q` suppresses those headers entirely, so the status and the body
need separate requests rather than a temp file that a read-only image would
reject.

The wget branch therefore issues two requests. Against a service on the same
bridge that is cheap, and cheaper than being wrong.

---

## ADR-0051 - Optional authentication rejects a bad token; it does not ignore it

**Context.** `GET /labs` serves anonymous visitors (who see PUBLIC labs) and
signed-in users (who see their own). `get_optional_user` resolved "the user, if
any" by decoding the bearer token and returning `None` on any
`AuthenticationError` — including an **expired** one.

So a caller whose token had aged out was silently treated as anonymous, and the
endpoint answered `200 []`. That is not an unhelpful answer, it is a wrong one:
an empty list means "you own no labs", not "you are not signed in".

Found live. `cyberforge lab ls` printed `No labs.` against a database holding
five. The CLI's refresh-on-expiry never fired, because from its point of view
nothing had failed — there was no error to react to. Two layers of graceful
degradation compounded into a confident falsehood.

**Decision.** Optional means **credentials may be absent**, not **credentials
may be wrong**.

- No `Authorization` header → anonymous, public view. Unchanged; this is the
  reason the dependency exists.
- A header carrying an expired, malformed, or orphaned token → **401**. The
  caller attempted to authenticate and failed, and is told so.

Safe to raise because the scheme is `HTTPBearer`, which reads the header only.
Nothing sends an `Authorization` header by accident, so there is no stale-cookie
path by which an ordinary anonymous visitor starts seeing 401s — the case that
would otherwise argue for swallowing.

The CLI was hardened alongside: the retry-on-expiry now keys on **HTTP 401**
rather than on whether the server's problem detail happened to contain the word
"token", and a refresh token that has itself expired produces "Run 'cyberforge
login' to sign in again" instead of the server's description of a token the
reader never knew existed.

**Consequences.** A client that sends a stale token now gets an error it can act
on — which is precisely what makes transparent refresh work at all. Four
regression tests, three of which fail against the pre-change dependency.

The general rule, worth stating because it has bitten twice in this codebase: a
fallback is correct only when the fallback answer is *true*. Degrading a
rejected credential to "anonymous" produced an answer that was not.

---

## ADR-0052 - The SPA document carries a CSP, and its one inline script is allowed by hash

**Context.** `SecurityHeadersMiddleware` sets a Content-Security-Policy, but it
runs on the backend — so the policy landed on **API responses**, which are JSON.
A CSP governs what a document may load and execute; on `application/json` it
governs nothing.

The document that actually loads and executes script is `index.html`, served by
nginx. It had four security headers and **no CSP at all**. Found by curling the
running container after fixing the `add_header` inheritance bug — the earlier fix
restored four headers to a set that had never contained the one that matters
most for this response.

**Decision.** nginx sets the policy on the static document:

```
default-src 'self'; script-src 'self' 'sha256-…'; style-src 'self' 'unsafe-inline';
img-src 'self' data:; font-src 'self' data:; connect-src 'self';
object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'
```

`index.html` carries exactly one inline script: the pre-paint theme guard that
stops a light-theme user seeing a dark flash. It is admitted by **hash**, not by
`'unsafe-inline'` — which would readmit every injected script the policy exists
to stop, making the directive decorative.

A nonce was considered and rejected. nginx cannot generate one without
`sub_filter` rewriting the HTML per request, which disables static-file caching
for the document, to protect a script that is static and built into the image.
A hash costs nothing at runtime.

`style-src` does keep `'unsafe-inline'`. React writes `style=` attributes for
measured layout and CSP2 browsers govern those under `style-src` with no hash
available. Stated rather than papered over: scripts are the injection vector
that matters and they are locked down; the style directive is doing less work
than it appears to.

**Consequences.** A hash is exact — reformat that script by one space and the
theme guard is silently blocked, with a console violation nobody reads in
production. `apps/frontend/src/styles/csp.test.ts` recomputes the hash from
`index.html`, asserts the policy contains it, asserts no *stale* hash lingers
after a script is removed, and asserts the policy is repeated in every `location`
that declares an `add_header` of its own — the inheritance rule that cost this
file its whole header set once already.

Verified in a real browser, not just by header inspection: the app is driven
through login, template discovery, ATT&CK filtering, and three routes with
**zero CSP violations and zero page errors**. A policy that has never been
exercised by the app it governs is a guess.

---

## ADR-0053 - Long work with a log gets its own row, and its own lease

**Context.** An image build takes minutes and produces a log the author needs in
order to fix a failure. Two things in the existing design do not fit it.

First, `Job.result` is a JSON column written once when the handler returns.
A build log has to be readable *while the build runs*, which a
write-once-at-the-end column cannot do.

Second, `jobs_lease_seconds` is global and defaults to 300. A twenty-minute
build under a five-minute lease is reclaimed by another worker three times over,
each reclaim starting a **duplicate build** of the same image. Raising the
global lease to twenty minutes would instead mean a worker that dies during an
ordinary five-second job leaves it stranded for twenty.

**Decision.** `ImageBuild` is its own table, beside `ImageScan` and for the same
reason: the *work* is a job, but the artefact outlives the job and is asked
different questions. `log` is a `Text` column appended in short transactions as
the build streams — deliberately **not** a storage object, because a build log
is small, is read by offset while still being written, and is meaningless
separated from the row saying what it was building.

`Job` gains a nullable `lease_seconds`. Null means the global default, so every
existing job is unaffected and no backfill is needed.

The handler ignores the session it is given and opens its own short transactions
instead. `db_pool_size` is 5; participating in the worker's transaction would
hold a fifth of the pool open for twenty minutes and block everything behind it.
Log chunks flush roughly every 64 KiB rather than per line — one transaction per
line would be thousands of round trips for a large build.

**Consequences.** Reading a log is `GET /images/builds/{id}/log?offset=`,
polled at 1 s. Byte offsets rather than line numbers, because the log is
appended to while being read and a line cursor breaks the moment a partial line
is flushed. The client detects a moved offset and resets rather than splicing
two unrelated regions together.

When SSE lands the same endpoint is driven by an event and only the client hook
changes.

---

## ADR-0054 - Image build is off by default, instructor-and-above, and audited

**Context.** Until now every image came from a registry — `_ensure_image` pulls
if missing and that was the whole story. Authoring a challenge therefore
required a terminal, which put the platform's central task out of reach of
anyone who did not already know Docker.

The reason it had not been built is that **a build is the most privileged thing
this platform can do**. A `RUN` instruction executes as root on the Docker
daemon's host. Every lab container runs under `cap_drop: ALL` as a non-root
user; a build has strictly more privilege than anything the isolation model
otherwise permits.

**Decision.** Three gates, deliberately redundant:

* `image_build_enabled`, default false — an operator's decision;
* the `image:build` permission, granted to **instructor and above but not to
  researcher**. A researcher can already run anything inside a lab, which is
  confined; a build is not confined, so the permission stops one rank higher;
* an audit record at `warning` severity naming who asked and for what.

`docker-compose.yml`'s hardened socket proxy sets
`BUILD: ${CYBERFORGE_IMAGE_BUILD_ENABLED:-0}` rather than a hard `0`. Left
hard-denied, the proxy would 403 every build while the API reported the feature
as enabled — the operator turns it on in one place and it silently fails in the
other. Both still default to off.

**There is no directory build context.** A `build: ./app` refers to a path on
the *author's* machine, which is not on the server; accepting it would be a
promise the platform cannot keep. Files arrive inline, so what is built is
exactly what was submitted and reviewable as such. The build context tar is
synthesised with a fixed `mtime`, without which identical inputs produce a
different context each time and the daemon's layer cache never hits.

Refused at request time rather than in the handler, so an author sees a 4xx they
can read instead of a job that fails minutes later: a missing `FROM`, a registry
host in the tag (nothing is ever pushed, so accepting one would mislead),
`VOLUME` (creates an untracked anonymous volume), and `ONBUILD` (defers
instructions, so reviewing the Dockerfile would not tell you what runs).

**Consequences.** The queue is at-least-once and a build is not idempotent — a
redelivery would rebuild, re-tag, and overwrite the first run's log. The handler
therefore returns early unless the row is still `queued`, and the job is
enqueued with `max_attempts=1`.

A failed `RUN` is reported by the daemon as an `errorDetail` message followed by
a *normal* end of stream — there is no exception. A build that ends with no
image and no error is recorded as **failed**, not succeeded: silence is not
success, and reporting it as such is the worst available outcome.

---

## ADR-0055 - SSE carries invalidation hints, not data

**Context.** Every page polls. That is correct and cheap when nothing is
happening, and wrong the moment something is: a lab takes ten seconds to start
and the user watches a stale status until the next tick.

The obvious design is to push the changed object. It is also the dangerous one.
A stream that carries content is a **second authorisation surface**, running in
parallel to the REST endpoints and sharing none of their checks. The first
mistake in it is a data leak rather than a stale page.

**Decision.** An event says *what changed*, never what it changed to:

    {"type": "lab.updated", "resource_type": "lab", "resource_id": "…",
     "owner_id": "…", "lab_id": "…"}

The client invalidates the matching query key and refetches through the REST
endpoint it was already authorised to call. **You cannot leak what you never
send** — which is what makes an unfiltered broadcast safe. The ids present are
ones any subscriber can already obtain from the API.

The stream is deliberately *not* filtered per recipient. Filtering would create
the impression of an authorisation boundary somewhere that must never be relied
on as one; the real boundary is the endpoint the client refetches through.

**One `bus.publish()` inside `EventRecorder.emit`** turns the whole platform
into an event source. Every lifecycle action already funnels through `emit`, so
no other call site knows the bus exists. `publish` is synchronous, non-blocking
and never raises: observing an operation must not be able to break it.

**Transport.** `GET /events/stream` is an ordinary authenticated HTTP GET, so
the whole middleware stack applies and there is no second auth path. The client
is `fetch` + a ~60-line parser rather than `EventSource`, which cannot set an
`Authorization` header — using it would force the token into a query string,
where `RequestContextMiddleware` logs it as `path`, or force cookies and with
them CSRF exposure.

**Consequences.** A slow subscriber gets a single `resync` rather than blocking
the publisher; the client's response is to refetch everything, which makes the
specific missed events irrelevant. Streams are capped at one hour and the client
reconnects with jittered backoff — `is_disconnected()` is the only "client went
away" signal and it is not guaranteed to arrive, so an uncapped stream leaks a
subscription per abandoned tab.

**The fallback poll stays.** A stream can be blocked by a proxy or a middlebox,
and a UI that silently stops updating is worse than one that updates slowly.
Live updates make the poll feel unnecessary; they do not make it removable. The
top bar shows "Polling" whenever the stream is not live, because a blocked
stream otherwise looks exactly like a quiet system.

**Known limitation, stated rather than discovered:** events originate in the API
process only. With `jobs_run_in_api=false` the worker is a separate process and
its events do not reach subscribers, so a background auto-sleep arrives on the
fallback poll. Redis pub/sub is the seam if that ever matters.

---

## ADR-0056 - A terminal session is a row, and the row is the authorisation

**Context.** ADR-0023 made the in-browser console one-shot deliberately: no
shell state, no `vi`, no tab completion, and the reasoning was that a subtly
wrong terminal is worse than none. That reasoning still holds for `ExecConsole`,
which stays. But "run `vim`" and "watch `top`" are real tasks, and a one-shot
command cannot do either.

A pty stream that is not persisted cannot be replayed, cannot be audited after
the fact, and cannot explain why it ended. So the session and its recording are
one feature rather than two.

**Decision.** `terminal_sessions` records the whole lifecycle: who, which
container, the exact argv permitted, byte counts, geometry, why it closed, and
the storage key of its recording.

Crucially the row also carries the **authorisation decision**, because the
socket cannot make one — see ADR-0057.

**Consequences.** `ExecConsole` is not replaced. It is the right tool when exec
is enabled but terminals are not, and it is the more auditable path: one
command, one recorded result. The container page offers both as tabs.

**No reconnect.** A pty cannot be resumed — the process is gone and its
scrollback with it. Reconnecting would hand back a *different* shell that looks
like the same one. The UI says the session ended and offers a new one.

---

## ADR-0057 - WebSocket authorisation is a single-use HTTP-minted ticket

**Context.** **No middleware runs for a `websocket` scope.** Not the rate
limiter, not CSRF, not `RequestContextMiddleware`, not `UnitOfWorkMiddleware`,
and not the `require(Permission…)` dependency chain. Every guarantee the rest of
the API gets for free is absent on this one path.

**Decision.** `POST /terminals` is an ordinary HTTP request with the full stack.
It checks the permission, both feature gates, the container's state and the
per-user session cap, then records the decision — **including the exact argv** —
on a row, and returns a single-use ticket.

The socket handler redeems the ticket and runs what the row says. It never
accepts a command from the client, because there is nowhere left to check one:
"run what the client asks" on that path would be unauthenticated exec.

The ticket is opaque, stored only as a SHA-256, valid for 30 seconds, and
redeemed by one **atomic conditional UPDATE** — a check-then-write would let a
leaked ticket be used twice. Every failure — unknown, expired, already redeemed —
returns the same message, because distinguishing them tells an attacker which
tickets exist.

**Rejected alternatives:**

* **token as a query parameter** — `RequestContextMiddleware` logs `path`, so an
  access token would land in our own logs, in nginx's, and in any `Referer`;
* **cookies** — undoes ADR-0006 and makes the endpoint CSRF-reachable, because
  browsers attach cookies to cross-origin WebSocket handshakes and there is no
  preflight to stop them.

The ticket travels in the **first message**, not the query string, for the same
logging reason.

**What the handler re-implements explicitly**, since middleware will not: a
per-user concurrent-session cap (the only limit, as no rate limiter runs);
audit records at open and close with byte counts; idle *and* max-duration
watchdogs closing with distinct 4000-range codes so the UI can explain itself;
manual `bind_request_context`; and short-lived transactions rather than one held
open for the socket's lifetime — four hours on one of five pool connections
would take a fifth of the pool out of service.

**Two traps fixed up front**, both of which produce a symptom that looks like
something else. `connect-src 'self'` — browsers disagree about whether it covers
`ws:`, and a CSP-blocked WebSocket fails with **no network entry at all**, so it
reads as the server never being contacted; `ws: wss:` are now listed explicitly.
And nginx will not proxy an upgrade without `Upgrade`/`Connection` headers,
returning a plain 200 that the client reports as a protocol error; a `map`
supplies them without breaking keep-alive for ordinary requests.

---

## ADR-0058 - Terminals record output only by default

**Context.** A recording makes a session reviewable, which is most of the point
of persisting one. It also captures whatever passed through the pty.

**Decision.** asciicast v2, stored as a **storage object** rather than a column —
a session can produce megabytes and a row should not. **Output only unless input
recording is explicitly enabled**, both server-side and per session.

Input recording captures keystrokes, and keystrokes include the password typed
at an `su`, `ssh` or `mysql` prompt. Those prompts do not echo, so the password
appears in the *input* stream and nowhere else — recording input is exactly the
thing that turns a session recording into a credential store.

When it is on, the asciicast header carries a title saying so and the UI shows a
badge in the terminal itself, not only in settings.

**Consequences.** Recordings are capped and truncated with a visible marker: a
`yes` loop produces megabytes a second. A chunk can end mid-codepoint because
the pty is a byte stream, so decoding replaces rather than raises — losing a
whole session to one split character would be absurd.

---

## ADR-0059 - xterm.js is a justified dependency

**Context.** The repo's standing rule is to avoid a dependency where a cheap
*correct* substitute exists. A sparkline is 40 lines of SVG; a Markdown subset
for lab briefs is 250 lines and safer than a library (ADR-0049).

**Decision.** A terminal emulator is not in that category. Escape sequences, the
alternate screen buffer, scroll regions, wide characters and scrollback are the
feature, not incidental to it — `vim`, `top` and `less` each break differently in
a hand-rolled emulator, and ADR-0023 already concluded that a subtly wrong
terminal is worse than none.

`@xterm/xterm` plus `@xterm/addon-fit` only. No `asciinema-player`: replay
writes recorded chunks into the same xterm instance on a timer, which is a small
amount of code once the emulator is already present.

**Consequences.** ~250 KB, loaded only on the container detail route, which is
already route-split. Resize is wired through to the pty via `exec_resize`;
without it `top` and `vim` render into the wrong geometry, which is the classic
symptom of a terminal that appears to work and is subtly broken.

---

## ADR-0060 - Flags live on a Challenge, never on a Lab or a Template

**Context.** The shipped "CTF jeopardy starter" template could not actually run
a CTF: the data model had no flag, no submission and no score. The obvious place
to put an answer key is the lab or template that contains the puzzle.

Both are wrong, for the same reason. `to_detail_dict` returns `Lab.config`
verbatim and a lab's owner can edit their own lab. `LabTemplate.spec` is dumped
into every template response *and* into the export document. An answer key in
either is an answer key handed to the person meant to find it.

**Decision.** A separate bounded context — `challenges`, `challenge_instances`,
`submissions`, `hints`, `hint_unlocks`, `ctf_events` — with the flag stored only
as a hash.

**No response on any challenge route contains a flag.** The response models are
written out field by field rather than derived with `from_attributes`, precisely
because a derived model would pick up a new `flag_*` column automatically and
nobody would notice. A regression test asserts no `ChallengeResponse` field name
contains "flag" except `flag_mode`.

Exactly one route returns a plaintext flag: `GET
/challenges/{id}/instances/{iid}/flag`, behind `challenge:manage`, so an
instructor can see what a player was supposed to find without solving it.

**Consequences.** `challenge:play` is a student grant — solving is what a
student account is for. `challenge:manage` stops at instructor rather than
researcher, because an author can read every answer.

Per-instance flags reach the container as a **file** by default, not an
environment variable: env vars are visible in `docker inspect` *and* in
CyberForge's own container detail page, so delivering a flag that way would
show it on a page the player can open.

---

## ADR-0061 - Two flag-comparison paths, and an attempt counter that works

**Context.** A flag is compared on every submission. There are two kinds and
they are not the same problem.

**Decision — hashing.** An author-chosen **static** flag is a low-entropy human
secret; a leaked database should not yield it to a wordlist, so it gets
**Argon2id** through the same hasher passwords use. A **per-instance** flag is a
server-generated uniform 128-bit value: Argon2 buys nothing against that — there
is no dictionary for uniform randomness — and would cost ~50 ms of CPU on every
submission for no benefit. Those get **sha256 + `compare_digest`**.

Using one mechanism for both would mean either a slow hash where it is pointless
or a fast hash where it is unsafe.

**Decision — rate limiting needs both layers.** The platform's per-identity
tier is not sufficient. A player with forty challenges open can brute-force any
one of them at forty times the intended rate, because each request targets a
different resource and the limiter sees them as unrelated. A per-`(user,
challenge)` attempt counter is the one that actually bounds guessing, and it is
enforced in the service rather than the limiter.

**Decision — what a submission records.** `correct`, the attempt number, and
`sha256(value)`. **Never the submitted value.** A near-miss typo followed by the
correct answer would otherwise put the flag in the audit record — where it is
retained longer than the challenge is. The hash is enough to spot a resubmitted
wrong answer and useless for recovering it.

**Consequences.** A wrong answer's message says nothing about how wrong it was;
"nearly" is a side channel. Surrounding whitespace is trimmed, because a pasted
flag almost always carries a trailing newline and that is not a wrong answer.
Case sensitivity is the author's choice and defaults to exact.

---

## ADR-0062 - Freeze is a filter; dynamic scores are computed, never stored

**Context.** A CTF scoreboard needs two things that look like they need
infrastructure: a freeze near the end, and scores that fall as more people solve
a challenge.

**Decision — freeze is a read-time predicate.** A frozen scoreboard is "solves
before `freeze_at`" — one `WHERE` clause. Materialising the standings at freeze
time would need a snapshot table, a job to populate it, a back-fill for events
created after the fact, and a reconciliation path for when the two disagree. All
of that to answer a question one predicate already answers.

Organisers see through the freeze; competitors do not, or it achieves nothing.

**Decision — dynamic scores are derived.** A challenge's value falls with its
solve count, computed on read. Writing the new value back would mean rewriting
every past solve on every new one, and a crash mid-rewrite leaves a scoreboard
that is simply wrong. Each solve stores `awarded_points` — what it was worth
*then* — so a later solver's arrival never changes an earlier score.

The first solver always gets full value. That is what makes the mechanic feel
fair rather than punitive.

**Decision — hint costs are subtracted during computation**, never written back,
for the same reason: a hint bought after a solve must not rewrite the solve. A
net score is floored at zero — someone who bought more hints than they scored is
on zero, not in debt.

**Team is resolved at submission time and denormalised** onto the submission
row, so a membership change does not retroactively move points between teams.

**Consequences.** The scoreboard is a query, not a subsystem: no snapshot table,
no scheduled job, no cache to invalidate. Publishing `scoreboard.changed` on the
Phase-3 event bus makes it live for free. Ties break on earliest last-solve,
which is the convention every CTF uses and the only one that is not arbitrary.

---

## ADR-0063 - Exposure publishes a port; the backend never joins a lab network

**Context.** Isolation is the default and ADR-0033 exists to keep it that way.
But an instructor sometimes genuinely needs a lab service reachable from the
host — to demo it, or to point an external tool at it.

An earlier note in the plan suggested attaching the backend to a lab network on
demand to proxy in. **That is withdrawn.** Attaching is *symmetric*: it gives
every container on that network a route back to the CyberForge API, which binds
`0.0.0.0`. Lab containers are deliberately vulnerable and frequently
attacker-controlled. Bridging the API to them is the worst option, not the
safest.

**Decision.** Exposure publishes a host port on a **dedicated routed network** —
the mechanism the platform already validates and audits — and the backend never
joins a lab network. It works by rewriting the service's own spec: the service
is moved onto a routed (non-`internal`) network and given a published port, then
the lab restarts, because a published port is fixed at container-create time.
Revoking reverts both.

Every exposure has a **required reason** and a **mandatory expiry**; a recurring
job reaps the expired ones. An exposure with no reason is one nobody can review;
one with no expiry is a permanently open port someone will forget. The routed
network is named per lab (`cf-exposed-<slug>`) and is never the main `cyberforge`
network that carries Postgres, Redis and MinIO.

Gated (`exposure_enabled`, off by default), `exposure:manage` (instructor+, since
it opens a hole in the isolation default), and audited at `warning`.

**Consequences.** If a true proxy is ever mandated it must be a **per-exposure
sidecar** on the dedicated network — never the main network, never the backend.
Stated plainly: the proxy is the most dangerous item in the whole plan and the
least valuable, because a routed network with a published port already does the
job through a validated, audited path.

---

## ADR-0064 - The payload workbench sends from inside the lab

**Context.** The question that started all of this — "how do I access the player
service" — turned out to mean "how do I *poke* the target", not "give me a
shell". A crafted HTTP request against a lab service, tweakable and replayable,
is the actual tool wanted.

The obvious implementation sends the request from the backend through
`net_guard`. It does not work: a lab service on an internal network is
unreachable from the API by design, and `net_guard` would refuse the internal
address anyway.

**Decision.** The request runs from **inside** the lab — via `exec` on a running
container on the lab's own network — exactly as verification does (ADR-0050). An
isolated lab is therefore fully testable and nothing about the isolation model
bends. A dedicated attacker box (`player`/`kali`) is preferred as the sender, so
a request against a wedged target is not blocked by the target.

Every crafted value — method, path, header, body — reaches the shell that runs
`curl` only as a `shlex.quote`d token. A payload is attacker-crafted by nature
here; a metacharacter inside a quoted token is inert, which is the property the
tests assert by construction. Methods are a closed set: this is an HTTP testing
tool, not a general request forge.

A seeded, editable **payload library** (SQLi, XSS, traversal, command injection,
SSTI) ships so the workbench is immediately useful, and saved requests let a user
keep and replay variants. Saved requests are owner-scoped — one user cannot read
or delete another's. `workbench:use` is a researcher grant, not a privileged
one, because sending from inside the lab opens nothing the lab did not already
expose to itself.

**Consequences.** A response is never persisted — only the request template is
saved. The captured body is capped, since a target can stream without end. The
same three-shell fallback logic as the verify probe would let this work in an
image with only `wget`, though `curl` is required for arbitrary methods and
bodies; without it the fallback is best-effort reachability.
