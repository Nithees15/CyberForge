# API

Base URL `/api/v1`. Interactive documentation at `/docs` (Swagger UI) and
`/redoc`, generated from the code and disabled automatically when
`CYBERFORGE_ENV=production`. The raw schema is at `/api/v1/openapi.json`.

**129 routes across 10 tags.**

---

## Authentication

### Signing in

```http
POST /api/v1/auth/login
Content-Type: application/json
X-Client-Type: api

{ "identifier": "admin", "password": "...", "remember_me": false }
```

`identifier` accepts either a username or an email address.

```json
{
  "access_token": "eyJhbGci...",
  "token_type": "bearer",
  "expires_in": 900,
  "expires_at": "2026-07-31T12:15:00Z",
  "refresh_token": "xK3...",
  "csrf_token": null
}
```

Send the access token on every request:

```http
Authorization: Bearer eyJhbGci...
```

### Two client modes

The `X-Client-Type` header selects the session mechanism (ADR-0006).

| | `web` (browsers) | `api` (scripts, CLI) |
| --- | --- | --- |
| Refresh token | httpOnly cookie | response body |
| CSRF | required on unsafe methods | not applicable |
| Access token | hold in memory | hold in memory |

Browsers get an httpOnly refresh cookie the page cannot read, plus a readable
CSRF cookie to echo in `X-CSRF-Token`. Bearer-authenticated requests are
CSRF-exempt because the browser will not attach that header cross-site.

### Rotation and theft detection

Refresh tokens are **single-use**. Every refresh issues a new one.

```
POST /auth/refresh { "refresh_token": "A" }   → 200, issues B
POST /auth/refresh { "refresh_token": "A" }   → 401, revokes the WHOLE family
POST /auth/refresh { "refresh_token": "B" }   → 401, B was in that family
```

Presenting a consumed token is treated as theft: the entire family from that
login is revoked and an `auth.refresh_reuse_detected` audit entry is written. Both
the attacker and the legitimate holder must sign in again — which is exactly what
makes the theft visible.

**If you are writing a client, deduplicate concurrent refreshes.** Six parallel
requests that all 401 must trigger *one* refresh, not six; otherwise you will
trip the detector yourself. The bundled SPA does this in `lib/api-client.ts`.

### Endpoints

| Method | Path | Purpose |
| ------ | ---- | ------- |
| POST | `/auth/register` | Self-service account. The **first** ever account becomes administrator |
| POST | `/auth/login` | Exchange credentials for tokens |
| POST | `/auth/refresh` | Rotate |
| POST | `/auth/logout` | Revoke this session, or all with `?all_sessions=true` |
| GET | `/auth/me` | Identity plus effective permissions |
| POST | `/auth/change-password` | Requires the current password; revokes all sessions |
| GET | `/auth/sessions` | Signed-in devices |
| DELETE | `/auth/sessions/{id}` | Revoke one |
| GET | `/auth/permissions` | The full role→permission matrix |
| GET | `/auth/roles` | Role catalogue with descriptions |

---

## Authorisation

Permissions are `resource:action`. `GET /auth/permissions` publishes the whole
matrix so a client can gate its UI from the server's rules instead of
duplicating them.

| Role | Summary |
| ---- | ------- |
| `administrator` | Everything |
| `instructor` | Researcher + manage anyone's labs + templates + audit + author challenges + image build + expose services |
| `researcher` | Full lifecycle over their **own** labs, networks, snapshots, reports + payload workbench |
| `student` | Run and read labs, play challenges; cannot create or destroy |
| `guest` | Read-only visibility into public labs and system status |

Roles are strictly monotonic — each is a superset of the one below, so a
promotion can never remove a capability.

A lab you may not see returns **404, not 403**. Confirming that a private
resource exists is itself an information leak.

---

## Errors

Every error is [RFC 9457](https://www.rfc-editor.org/rfc/rfc9457) Problem
Details, served as `application/problem+json`.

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

Branch on `code`, never on the human-readable `detail`.

| Status | Common codes |
| ------ | ------------ |
| 400 | `bad_request`, `invalid_sort_field`, `plugin_error` |
| 401 | `unauthenticated`, `invalid_credentials`, `token_expired`, `token_invalid` |
| 403 | `permission_denied`, `inactive_user`, `csrf_failed` |
| 404 | `not_found` |
| 409 | `conflict`, `already_exists`, `invalid_state_transition` |
| 413 | `payload_too_large` |
| 422 | `validation_error` (with a per-field `errors` array) |
| 429 | `rate_limited` (with `Retry-After`) |
| 501 | `not_implemented` — deliberately scaffolded, not built |
| 502 | `docker_operation_failed` |
| 503 | `docker_unavailable`, `storage_unavailable`, `insufficient_resources`, `ai_disabled` |

Validation errors are field-scoped:

```json
{
  "code": "validation_error",
  "errors": [
    { "field": "services.0.ports.0.host", "message": "Host port 80 is privileged (<1024); choose a port >= 1024", "type": "value_error" }
  ]
}
```

Unexpected failures return a 500 carrying `request_id` and nothing internal —
quote it and grep the logs.

---

## Pagination

Collections share one contract:

```
GET /api/v1/labs?page=2&page_size=25&sort=-created_at&q=nmap
```

```json
{
  "items": [ ... ],
  "meta": { "total": 137, "page": 2, "page_size": 25, "pages": 6,
            "has_next": true, "has_previous": true }
}
```

`sort` takes comma-separated fields, `-` for descending. Fields are validated
against a per-endpoint allow-list, so an unknown column is a 400 rather than
reaching `ORDER BY`.

---

## Labs

### Lifecycle

```http
POST /api/v1/labs/{lab_id}/actions/{action}
```

`start` · `stop` · `sleep` · `resume` · `restart` · `archive` · `unarchive`

```json
{
  "result": {
    "action": "start",
    "status": "running",
    "succeeded": ["web", "db"],
    "failed": { "scanner": "image pull failed: not found" },
    "partial": true,
    "message": "2 of 3 services started; 1 failed"
  },
  "lab": { ... }
}
```

**Partial failure is reported honestly.** Two of three services starting is not
a success and not a total failure, and the response says which one failed.

Illegal transitions return 409 with `allowed_actions`. Every lab response also
carries `allowed_actions`, and `GET /labs/state-machine` publishes the whole
graph — so a client should never need to discover a rule via a 409.

**Sleep frees CPU and keeps memory** (containers are paused, in-container state
survives). **Stop frees memory** (containers are removed; volumes are kept).

### Endpoints

| Method | Path | Permission |
| ------ | ---- | ---------- |
| GET | `/labs` | `lab:read` |
| POST | `/labs` | `lab:create` |
| GET | `/labs/stats` | authenticated |
| GET | `/labs/state-machine` | authenticated |
| GET | `/labs/tags` | authenticated |
| GET/POST | `/labs/templates` | `template:read` / `template:write` |
| GET | `/labs/templates/attack-coverage` | `template:read` |
| POST | `/labs/templates/{id}/instantiate` | `lab:create` |
| POST | `/labs/{id}/verify` | `lab:read` |
| POST | `/labs/import` | `lab:import` |
| GET/PATCH/DELETE | `/labs/{id}` | `lab:read` / `lab:update` / `lab:delete` |
| POST | `/labs/{id}/restore` | `lab:delete` |
| POST | `/labs/{id}/clone` | `lab:create` |
| GET | `/labs/{id}/export` | `lab:export` |
| POST | `/labs/{id}/favorite` | `lab:read` |
| POST | `/labs/{id}/actions/{action}` | `lab:control` |
| POST | `/labs/{id}/reconcile` | `lab:read` |
| POST/PATCH/DELETE | `/labs/{id}/services[/{sid}]` | `lab:update` |
| GET/POST | `/labs/{id}/snapshots` | `lab:snapshot` |
| POST | `/labs/{id}/snapshots/{sid}/restore` | `lab:snapshot` |

### Template discovery

`GET /labs/templates` accepts `category`, `difficulty`, `tag`, `attack` and `q`.

`attack` matches a MITRE ATT&CK technique **id** exactly. Ids are used rather
than names because names change between ATT&CK releases and ids do not
(ADR-0047). Matching is exact, not prefix: `T119` does not match `T1190`.

`GET /labs/templates/attack-coverage` summarises the whole corpus:

```json
{ "techniques": [{ "technique_id": "T1190", "count": 5, "templates": [...] }],
  "technique_count": 14,
  "template_count": 14,
  "templates_tagged": 6 }
```

`templates_tagged` against `template_count` is published deliberately — a
coverage figure without its denominator overstates what is covered.

The built-in catalog ships six well-known targets under stable slugs that
external content may link: `player/kali`, `web/dvwa`, `web/juice-shop`,
`web/webgoat`, `web/bwapp`, `network/metasploitable2`. Every one declares an
`internal` network and publishes no host port; exposing one is a decision the
person running it makes.

### Guided labs and verification

A lab may carry two optional keys in `config`:

- `brief_markdown` — what the exercise is, in Markdown;
- `success_check` — how the platform decides it is done.

`POST /labs/{id}/verify` evaluates the check and returns a **three-way** result:

```json
{ "passed": false, "unverifiable": true,
  "detail": "This lab declares no success check.",
  "hint": null, "checked_at": "…" }
```

`unverifiable` is neither a pass nor a failure. A missing or malformed check is
an authoring mistake, and reporting it as failure would tell the learner they
got something wrong that was never asked (ADR-0046).

`http` and `tcp` checks run **inside** the lab, so an isolated lab is still
gradeable and no probe leaves the API process. A `flag` check compares with
`compare_digest` and never echoes the expected value.

### Snapshots — what they capture

A snapshot always records the lab **definition** plus runtime metadata: service
specs, image references, network layout and the lab's status at capture time.

Volume contents are captured only when **both** gates are open: the server-side
`CYBERFORGE_SNAPSHOT_VOLUME_CAPTURE_ENABLED` setting and `include_volume_data`
on the request. Container filesystem layers are **never** captured. The manifest
says exactly which applies:

```json
{ "captures_definition": true,
  "captures_volume_data": false,
  "captures_container_filesystem": false }
```

`captures_volume_data` and `volume_archive_count` appear on the snapshot summary
as well as the detail, so a list of snapshots shows which ones hold data.

Volume capture requires a **running** lab — Docker reads a path only through a
container. A stopped lab is refused rather than quietly downgraded to a
definition-only snapshot. Bind and tmpfs mounts are skipped. An oversized volume
is refused mid-stream rather than truncated (ADR-0048).

Restore requires a **stopped** lab and takes a safety snapshot first, so it is
reversible. With `restore_volume_data`, the archives are staged and written on
the lab's **next start**, between container creation and start — there is no
container to write into at restore time.

### Import/export

`GET /labs/{id}/export` produces a checksummed, self-contained JSON document.
Runtime identifiers (container ids, Docker network ids) are excluded — they are
meaningless on another host and would be misleading.

`POST /labs/import` recreates it. Imported labs are **always** private drafts:
an import must never silently publish a lab to other users.

---

## Containers, networks, storage

| Method | Path | Notes |
| ------ | ---- | ----- |
| GET | `/docker/info` | `available: false` is a normal state, not an error |
| GET | `/containers` | Annotated with the owning lab |
| GET | `/containers/{id}` | Credential-looking env values are masked |
| GET | `/containers/{id}/logs` | `?tail=&since=&timestamps=` |
| POST | `/containers/{id}/{start\|stop\|restart}` | `container:control` |
| POST | `/containers/{id}/exec` | **Disabled by default** — see below |
| GET | `/images`, `/volumes` | |
| POST | `/docker/prune/{resource}` | Administrator; engine-wide, audited |
| GET/POST | `/networks` | Subnet overlap is rejected |
| GET | `/networks/topology` | Graph for the visualisation |
| GET | `/networks/{id}/rules/effective` | Each rule reports whether it is truly enforced |
| POST | `/storage/upload` | Multipart; platform-owned kinds are refused |
| GET | `/storage/{id}/download` | Streamed; authorisation enforced here |

### Container exec

`POST /containers/{id}/exec` runs a **single non-interactive** command and
returns captured output. This is remote code execution inside a lab container,
so it is:

- disabled unless `CYBERFORGE_DOCKER_EXEC_ENABLED=true`,
- restricted to administrators,
- audited with the full command line.

### Interactive terminals

`POST /terminals` mints a **single-use ticket**; the WebSocket at
`/terminals/{id}/attach` redeems it and streams a pty. All authorisation happens
at mint time over ordinary HTTP, because no middleware runs for a WebSocket
scope — the ticket is opaque, hashed, 30-second TTL, single-use, and carries the
exact argv permitted (ADR-0057). The ticket travels in the first message, never
the query string. Sessions record to asciicast, **output only** unless input
recording is explicitly enabled, which captures typed passwords (ADR-0058).

Gated on `CYBERFORGE_TERMINAL_ENABLED` **and** `CYBERFORGE_DOCKER_EXEC_ENABLED` —
a terminal is exec with persistence, so it needs exec too.

`ExecConsole`'s one-shot `POST /containers/{id}/exec` stays: it is the right tool
when exec is on but terminals are off, and the more auditable path.

### Image build

`POST /images/build` queues a build from an inline Dockerfile and returns a 202;
follow it at `/images/builds/{id}/log?offset=`. A `RUN` executes as root on the
Docker host — the platform's most privileged operation — so it needs
`CYBERFORGE_IMAGE_BUILD_ENABLED`, the `image:build` permission (instructor+, not
researcher), and is audited (ADR-0054). There is no directory context; files are
inline.

### Live updates

`GET /events/stream` is a `text/event-stream` of **invalidation hints** — each
event names a changed resource, never its content, so it cannot leak (ADR-0055).
The client refetches through the ordinary REST endpoint. `resync` means refetch
everything.

### Challenges and the scoreboard

`GET/POST /challenges`, `/challenges/{id}/submit`, `/challenges/scoreboard`,
`/challenges/events`. Flags live on a `Challenge`, hashed, and **never appear in
any response** — the one exception is `/challenges/{id}/instances/{iid}/flag`
behind `challenge:manage` (ADR-0060). A submission stores a hash of the answer,
never the answer (ADR-0061). Scoreboard freeze is a read-time filter and dynamic
scores are computed on read (ADR-0062).

### Exposure and the payload workbench

`POST /labs/{id}/exposures` publishes one service on a host port, time-boxed and
audited, on a dedicated routed network — the backend never joins a lab network
(ADR-0063). Gated on `CYBERFORGE_EXPOSURE_ENABLED`, `exposure:manage`.

`POST /labs/{id}/workbench/send` fires a crafted HTTP request at a lab service
**from inside the lab**, so an isolated lab is testable without opening anything
(ADR-0064). A seeded payload library and owner-scoped saved requests back it.

### Firewall enforcement

Rules carry an `enforcement` field:

- `docker_internal` — genuinely enforced. The network is `internal`, so it has
  no route to the host or the internet.
- `advisory` — recorded and displayed, **not** packet-filtered.

Host `iptables` manipulation is not portable to Docker Desktop, so v1 relies on
Docker's own isolation and is explicit about the boundary rather than implying
per-port filtering it does not perform (ADR-0024).

---

## Reports

```http
POST /api/v1/reports
{ "kind": "lab_summary", "format": "html", "lab_id": "...", "store": true }
```

Kinds: `lab_summary`, `system_status`, `audit_trail`, `resource_usage`,
`snapshot_inventory`, `full_export`. Formats: `markdown`, `html`, `json`.

All three formats render from one intermediate document model (ADR-0019), so
their content cannot drift. HTML output inlines its CSS and references no
external asset — an exported report opens correctly with no network access.

---

## System and monitoring

| Method | Path | Notes |
| ------ | ---- | ----- |
| GET | `/dashboard` | Everything the dashboard needs, in one request |
| GET | `/system/info` | Version, uptime, and the feature flags the UI reads |
| GET | `/system/resources` | On-demand sample; `cpu.warming_up` on the first one |
| GET | `/system/resources/availability` | Whether a lab can start, and why not |
| GET | `/system/resources/history` | `enabled: false` unless opted in |
| GET | `/system/updates` | Always `check_performed: false` — no remote call |
| GET | `/notifications`, `/audit` | |
| GET | `/health`, `/health/ready` | Unauthenticated |
| GET | `/metrics` | Prometheus text format |

`/dashboard` is deliberately one aggregate endpoint. Six parallel requests on
page load cost more in round-trips and auth checks than this query batch.

`/health/ready` returns 200 for `healthy` **and** `degraded`, and 503 only when
PostgreSQL is unreachable — so a Redis outage does not make an orchestrator
restart a perfectly serviceable container.

---

## AI

```http
GET /api/v1/ai/status
```

```json
{
  "enabled": false,
  "provider": "null",
  "reachable": false,
  "message": "AI features are not implemented in CyberForge v1. ...",
  "capabilities": [ { "name": "chat", "implemented": false, "planned_for": "v2.0" }, ... ]
}
```

**v1 ships no AI.** No LLM client, no embeddings, no vector store, no RAG, no
agents, no speech or vision. No AI dependency is installed and no external
service is contacted.

The endpoint exists so clients can discover that in a structured way — the SPA
calls it once at startup and hides AI navigation entirely rather than rendering
controls that would fail. Provider Protocols are defined in
`app/services/ai/interfaces.py`; adding one later changes no existing contract.

---

## Rate limiting

Three tiers, applied per user id (or per IP when unauthenticated):

| Tier | Default | Applies to |
| ---- | ------- | ---------- |
| `default` | 300/minute | Safe methods |
| `mutation` | 60/minute | POST/PATCH/PUT/DELETE |
| `auth` | 10/minute | Login, refresh, register, password change |

Auth endpoints burn both the auth budget and the global one, so a brute-force
attempt is throttled twice. Responses carry `RateLimit-Limit`,
`RateLimit-Remaining` and `RateLimit-Reset`; a 429 carries `Retry-After`.

---

## Conventions

- `Content-Type: application/json` unless uploading.
- Unknown fields in a request body are **rejected** (422), so a typo is reported
  rather than silently ignored.
- Timestamps are ISO-8601 UTC.
- IDs are UUID v4 strings.
- `X-Request-ID` is echoed on every response; send your own to correlate.
