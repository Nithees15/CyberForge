# Security

CyberForge manages Docker on your machine and runs untrusted software inside
containers. This document states what it protects, what it does **not** protect,
and why.

Read the two structural risks first. They are inherent to what the platform does,
not bugs to be fixed later.

---

## Two things you must understand

### 1. The Docker socket is mounted into the backend

```yaml
volumes:
  - /var/run/docker.sock:/var/run/docker.sock:ro
```

Access to the Docker socket is **equivalent to root on the host**, regardless of
the `:ro` flag — read-only prevents modifying the socket file, not issuing API
calls through it. A caller who can reach the Docker API can start a privileged
container that mounts the host filesystem.

This is unavoidable: the platform's purpose is to manage containers.

**What follows from it:**

- Anyone with `container:control` or `lab:control` can influence the Docker
  daemon, and therefore the host.
- Treat administrator accounts as root-equivalent.
- Do not expose CyberForge to an untrusted network.
- On a shared machine, run it in a VM.

Mitigations in place: the backend runs as an unprivileged user (added to the
docker group), every Docker call is permission-gated and audited, and `exec` is
disabled by default.

### 2. Plugins are trusted code

An enabled plugin is imported into the backend process and runs with its full
privileges: database access, filesystem access, network access. **There is no
sandbox.**

What *is* enforced:

| Control | Effect |
| ------- | ------ |
| Path confinement | Plugin paths are resolved (following symlinks) and must stay inside `PLUGINS_DIR` |
| Opt-in loading | Installing registers a plugin; only *enabling* imports its code |
| Namespaced imports | Modules load under `cyberforge_plugins.*` and cannot shadow application modules |
| Route namespacing | Routers mount under `/api/v1/plugins/{slug}` and cannot shadow core routes |
| Manifest validation | An inconsistent manifest is rejected *before* any import |
| API versioning | A mismatched major version is marked `incompatible`, not loaded hopefully |

Those prevent accidents and path-traversal tricks. They do not contain a
malicious plugin. Install plugins with the same care as a Python package added
to your backend.

---

## What is protected

### Passwords

Argon2id (ADR-0004) — `time_cost=2`, `memory_cost=64 MiB`, `parallelism=2`.
Chosen over bcrypt for the current OWASP recommendation and no 72-byte
truncation footgun. `needs_rehash()` runs on every successful login, so
parameter upgrades migrate existing hashes transparently.

Policy: 12 characters minimum, at least three of four character classes, not on
a common-password denylist, and not containing the username or email.

### Sessions

| Token | Lifetime | Storage | Properties |
| ----- | -------- | ------- | ---------- |
| Access | 15 min | Client memory only | Stateless JWT, `typ` claim prevents replay as refresh |
| Refresh | 14 days | httpOnly cookie (browser) | Opaque, SHA-256 at rest, single-use, rotating |

Refresh tokens carry a `family_id`. Presenting a consumed token revokes the
entire family (ADR-0005), so a stolen token is usable at most once and the theft
surfaces on the legitimate user's next refresh.

The access token is never written to `localStorage` — that would make it
exfiltratable by any XSS.

Brute-force protection: 8 consecutive failures locks the account for 15 minutes.
The counter is committed *before* the 401 is raised (ADR-0030); without that the
transaction rollback would discard it and lockout would never engage.

Login responses are identical for an unknown user and a wrong password, and a
dummy Argon2 verification runs for unknown users so timing does not leak account
existence either.

### Authorisation

Two independent layers (ADR-0007): permissions grant access to a class of
resource, ownership to an instance. Denials are audited — a pattern of them is
exactly what an operator needs to see.

Privilege escalation is blocked explicitly: a non-administrator cannot assign the
administrator role or grant superuser, no one can deactivate their own account,
and the last administrator cannot be removed or demoted.

Changing a user's role revokes their refresh tokens, bounding the window in which
an already-issued access token still carries the old scopes to one access-token
lifetime.

### Injection

- **SQL** — every query is built through SQLAlchemy and parameterised by
  construction. No string interpolation anywhere. Sort fields are allow-listed,
  so a client-supplied `?sort=` cannot reach `ORDER BY` with an arbitrary name.
- **Path traversal** — uploaded filenames are reduced to their final path
  segment before influencing an object key; plugin directories must be a single
  segment and are re-checked after resolution; the filesystem storage backend
  verifies every resolved path stays under its root.
- **Command injection** — container `exec` takes an argument **list**, never a
  shell string, so there is no shell to inject into.

### CSRF

Double-submit cookie (ADR-0006). Enforced on unsafe methods for
cookie-authenticated requests. Bearer-authenticated requests are exempt because
a browser will not attach an `Authorization` header cross-site.

### Transport and headers

Every response carries `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
`Referrer-Policy: strict-origin-when-cross-origin`, a `Permissions-Policy`
denying geolocation/microphone/camera, and a strict CSP (`script-src 'self'`, no
`unsafe-inline` for scripts). HSTS is added in production.

### Lab isolation

Networks are `internal` by default: no route to the host or the internet. That is
the mechanism that makes malware-analysis labs meaningful.

Containers drop `ALL` capabilities by default. `privileged` is available because
some kernel-exploitation labs genuinely need it, but is off unless requested.

Bind-mounting `/var/run/docker.sock`, `/etc`, `/root`, `/proc`, `/sys`, `/boot`
or `/dev` is **rejected at validation** — those would escape every boundary the
platform provides.

Host ports below 1024 are rejected: they need root and are a common source of
confusing failures.

### Secrets

- Refresh tokens: SHA-256 digests only, never raw.
- API keys: prefix (for logs) plus digest; the full key is shown once.
- Container environment values whose names look credential-like are masked in API
  responses — imperfect, but strictly better than echoing seeded lab credentials
  into the UI and logs.
- `Settings.masked()` redacts secrets from any dump.

### Audit trail

Append-only (ADR-0016): never updated, never deleted through the API. Actor
identity is denormalised so the trail survives account deletion. Records include
IP, user agent and request id.

Denials, failed logins and refresh-token reuse are all committed before their
exception propagates, so a rollback cannot erase them.

---

## What is *not* protected

Stated plainly, because a security tool that overstates its guarantees is worse
than one that does not make them.

| Not protected | Why |
| ------------- | --- |
| **Host compromise via Docker** | Inherent — see above |
| **Malicious plugins** | No sandbox; plugins are trusted code |
| **Container escape** | Container isolation is not a security boundary against a determined kernel exploit. Use a VM for live malware detonation — the bundled sandbox template says so |
| **Per-port firewall rules** | Rules on routed networks are `advisory`. Only `internal` network isolation is genuinely enforced (ADR-0024) |
| **Multi-tenancy** | CyberForge is single-operator. RBAC separates *roles*, not *tenants* |
| **Rate limiting across workers** | The in-memory fallback is per-process. Run Redis for multi-worker deployments |
| **Encryption at rest** | Use encrypted disks. CyberForge does not encrypt database or object-store contents |
| **Secrets management** | Environment variables. No Vault integration |

---

## Deployment hardening

Before anything beyond localhost:

```bash
# 1. Generate a real secret key
python -c "import secrets; print(secrets.token_urlsafe(64))"

# 2. Change every default credential
CYBERFORGE_SECRET_KEY=<generated>
CYBERFORGE_BOOTSTRAP_ADMIN_PASSWORD=<strong>
POSTGRES_PASSWORD=<strong>
MINIO_ROOT_PASSWORD=<strong>
GRAFANA_ADMIN_PASSWORD=<strong>

# 3. Production mode — disables /docs, enables HSTS
CYBERFORGE_ENV=production
CYBERFORGE_DEBUG=false
CYBERFORGE_LOG_FORMAT=json

# 4. HTTPS
CYBERFORGE_REFRESH_COOKIE_SECURE=true

# 5. Restrict CORS to the real origin
CYBERFORGE_CORS_ORIGINS=https://cyberforge.example.com

# 6. Leave exec disabled unless you need it
CYBERFORGE_DOCKER_EXEC_ENABLED=false
```

Then:

- Do not publish the PostgreSQL, Redis or MinIO ports. Remove those `ports:`
  entries from `docker-compose.yml`; the services still reach each other on the
  internal network.
- Put a TLS-terminating reverse proxy in front.
- Run Redis so rate limiting is shared across workers.
- Back up PostgreSQL and MinIO (see [DEPLOYMENT.md](DEPLOYMENT.md)).
- Review `GET /api/v1/audit` periodically, especially `result=denied`.

---

## Reporting a vulnerability

Open a private security advisory on the repository. Please include reproduction
steps and the affected version. Do not open a public issue for an unpatched
vulnerability.

---

## Hardening the Docker socket

CyberForge manages containers, so it needs to talk to a container runtime. On a
single host that means the Docker socket, and anything that can reach the socket
can start a privileged container that mounts the host filesystem. That is
inherent, not a bug — but the surface can be narrowed.

```bash
docker compose --profile hardened up -d
```

```bash
# .env
CYBERFORGE_DOCKER_HOST=tcp://docker-proxy:2375
```

The proxy exposes only the endpoints the platform uses — containers, images,
networks, volumes, info, and exec when it is enabled — and denies build, commit,
swarm, secrets, configs and plugin load outright. A compromised backend can
still manage containers; it can no longer ask the daemon to build an image or
read a swarm secret.

The proxy holds the real socket, so it becomes the trust boundary rather than
removing one. Schedule it on the same node as the labs and nothing else.

---

## Audit chain anchoring

Audit entries are hash-chained, which detects modification — but only against a
copy of the head that lives somewhere the database cannot rewrite. An attacker
with write access can edit an entry, recompute every hash after it, and leave a
chain that verifies cleanly.

An hourly job publishes the current head to two places outside the database:

- the structured log stream, as `audit_chain_anchor` at `warning` level
- an `audit.chain_anchor` webhook event, if you subscribe one

Ship your logs off-host, or point a webhook at something you control, and retain
those values. Comparing a later `GET /api/v1/audit/verify` against a retained
anchor is what turns "this chain is self-consistent" into "this chain has not
been rewritten".
