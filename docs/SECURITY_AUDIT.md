# Security audit — 2026-07-31

A full review of the platform: automated dependency and static scanning, then a
manual audit of the surfaces where a mistake is expensive. Six defects were
found and fixed, each with a regression test that fails against the pre-fix code.

Verified after the fixes: 551 backend tests, 93 frontend, `mypy --strict` clean,
`alembic check` no drift, 33 end-to-end smoke checks against real PostgreSQL.

> **Later addendum.** Installing and running the platform for the first time
> surfaced six further defects, two of them security-relevant. They are recorded
> in [FIRST_RUN_REPORT.md](FIRST_RUN_REPORT.md) and summarised at the end of this
> document. Current state: 605 backend tests, 93 frontend, 29/29 live checks.

---

## Findings

### 1. Privilege escalation — `is_superuser` without a role change · **HIGH** · fixed

`UserService.update` ran `_guard_privilege_escalation` only when the payload
contained a `role`. A request of `{"is_superuser": true}` alone skipped the
guard completely.

Anyone holding `user:write` — which is grantable to a non-administrator through
a custom role — could promote themselves or any other account to superuser. The
guard itself was correct; it was simply unreachable.

```python
# before
if new_role is not None:
    self._guard_privilege_escalation(actor, new_role, is_superuser=data.get("is_superuser"))

# after
if new_role is not None or "is_superuser" in data:
    self._guard_privilege_escalation(actor, new_role or user.role, is_superuser=...)
```

Tests: `test_is_superuser_cannot_be_granted_without_a_role_change`,
`test_self_promotion_to_superuser_is_refused`, and
`test_a_superuser_may_still_grant_superuser` to confirm the legitimate path
still works.

---

### 2. Server-side request forgery via webhook URLs · **HIGH** · fixed

`WebhookService.deliver` posted to a user-supplied URL with no address
validation. The only check was that the string started with `http`.

Worse than a blind SSRF: the response body is stored on the delivery record and
readable through `GET /webhooks/{id}/deliveries`. That makes it a **full-read**
SSRF — an attacker registers a webhook pointing at
`http://169.254.169.254/latest/meta-data/`, triggers any event, and reads cloud
instance credentials out of the delivery log. On a single-host install the same
primitive reaches the Docker daemon, PostgreSQL, Redis and the API itself.

Fixed with `app/core/net_guard.py`: resolve the host and refuse private,
loopback, link-local, multicast, reserved and unspecified addresses;
IPv4-mapped IPv6 is unwrapped so `::ffff:127.0.0.1` cannot smuggle loopback
past an IPv4 check; a small port blocklist covers services that are never a
webhook receiver; redirects are disabled, since a 302 to `127.0.0.1` would
otherwise defeat the whole check.

Applied at **registration** (fail fast) and again at **delivery** (DNS can
change under a stored URL). `CYBERFORGE_ALLOW_PRIVATE_OUTBOUND_REQUESTS`
re-opens it for deployments whose receivers genuinely live on a private network.

Initially this left a DNS-rebinding window, because httpx resolved the hostname
again on connect. That is now closed by pinning — see the follow-up section.

---

### 3. SSRF via the OIDC issuer and JWKS fetch · **MEDIUM** · fixed

Four server-side fetches took administrator-supplied URLs: discovery, token
exchange, JWKS and userinfo. Admin-gated, so lower severity than the webhook
path, but still a proxy into the internal network. All four now go through the
same guard, plus a check when the provider is created.

---

### 4. Broken object-level authorisation on engagements and findings · **HIGH** · fixed

`engagement:read` and `finding:read` are part of the base grant **every**
authenticated role holds, including `student` and `guest`. Every endpoint that
required only those permissions did no ownership check.

Any authenticated account could therefore read every engagement in the
deployment: client names, scope, rules of engagement, findings with full
reproduction steps, and attached evidence. For a tool whose entire purpose is
holding client-confidential assessment data, that is the most serious of the
six.

Fixed with `_ensure_can_read`: the owner, a member of the engagement's team, or
a holder of `engagement:manage_all`. Findings are reached by their own id, so
`_finding_for` walks up to the parent engagement before returning one. Refusals
are `404`, not `403`, so the response does not confirm that an id exists.

Tests cover a student being refused the engagement, its findings, an individual
finding and its statistics — plus the owner still having access.

---

### 5. Open redirect in the SSO callback · **MEDIUM** · fixed

```python
"next": next_path if next_path.startswith("/") else "/"
```

The comment above this line claimed it prevented an open redirect. It did not:
browsers read `//evil.example` as a protocol-relative **absolute** URL, and
several normalise `/\evil.example` the same way. A phishing flow could send a
victim through a genuine CyberForge login and land them on an attacker page,
with the credibility of a real authentication behind it.

`_safe_next` now rejects `//`, `/\`, embedded schemes and encoded variants.

---

### 6. Header injection via report filename · **MEDIUM** · fixed

`Content-Disposition` was built by interpolating the user-supplied report title
into a quoted filename. A title containing `"` broke out of the quotes and
injected further header parameters, allowing filename spoofing (for example
presenting a JSON report as `.exe`). The title is now reduced to
`[A-Za-z0-9._-]`.

The storage download path used the same pattern but was already safe: uploaded
filenames pass through `_safe_filename`, which strips quotes.

---

## Dependency vulnerabilities

| Package | Advisories | Action |
| --- | --- | --- |
| starlette 0.48.0 | 5 (Host-header URL reconstruction, Range quadratic DoS, StaticFiles SSRF on Windows, path-based URL reconstruction, form limits) | **Upgraded** to ≥ 1.3.1 via FastAPI ≥ 0.121 |
| react-router-dom | RSC-mode CSRF bypass | **Not exposed** — see below |
| eslint, @vitest/coverage-v8 and transitives | 8 | Dev-only; not shipped |
| pytest | tmp-dir DoS | Dev-only; local-user attack |

**react-router-dom.** Every version from 7.12.0 to 8.2.0 is affected and there
is no forward fix — npm's suggested remediation is a *downgrade* to 7.11.0. The
advisory applies to React Router's RSC mode; CyberForge uses `createBrowserRouter`
in SPA mode with no server runtime, so the vulnerable code path does not exist
here. Downgrading for an unreachable issue would cost features for no security
gain, so it is documented instead and will be upgraded when a fixed release
lands.

---

## Checked and found sound

Not everything reviewed was broken. These were examined and needed no change:

- **Container exec** — gated on `CYBERFORGE_DOCKER_EXEC_ENABLED`, restricted to
  administrators, and audited with the full command line.
- **Storage path traversal** — `_resolve` compares against the resolved root;
  `_safe_filename` keeps only the final path segment and an allow-listed
  character set.
- **Storage object access** — already checked ownership via `_can_access`.
- **Report HTML** — every interpolation passes through `html.escape`.
- **Frontend XSS** — no `dangerouslySetInnerHTML` or `innerHTML` anywhere.
- **Mass assignment** — every `setattr` loop is fed by a Pydantic model with
  `extra="forbid"`, so only declared fields can be reached.
- **Credential leakage** — `to_dict()` does include `hashed_password`, but every
  path runs through a `response_model` that drops it. Fragile rather than
  broken; worth narrowing if a future endpoint returns a raw dict.
- **Webhook signature comparison** — `hmac.compare_digest`, not `==`.
- **Refresh-token theft** — reuse revokes the whole family, and the write is
  committed before the exception (ADR-0030).

---

## Residual risk — follow-up pass

The first pass left four items open. Three have since been closed; the fourth is
inherent and now has a supported mitigation.

### DNS rebinding against the outbound guard · **closed**

The guard resolved a hostname, approved the address, and then handed the
*hostname* to httpx — which resolved it again on connect. A name answering
differently on the second lookup would slip past.

`net_guard.guarded_client` now installs a `_PinnedBackend` into httpcore's
connection pool. `connect_tcp` receives the hostname and substitutes the address
that was validated, so the second lookup never happens. TLS is unaffected: the
handshake still uses the original hostname for SNI and certificate verification,
so pinning does not weaken certificate checking. The backend also refuses unix
sockets outright — the Docker daemon listens on one.

Both webhook delivery and all four OIDC fetches use the pinned client.

### SSO never exercised against an identity provider · **closed**

`tests/integration/test_sso_flow.py` runs the whole flow against a mock IdP with
a real RSA key and real JWTs: discovery and its cache, the PKCE authorization
URL, token exchange, JWKS verification, claim mapping, and JIT provisioning.

The negative cases are the point — wrong nonce, wrong audience, wrong issuer,
expired token, and a token signed by an attacker-controlled key that carries the
*same* `kid` as the real one. Each must be rejected, and each is. Domain
allow-listing, `auto_provision=false`, and linking to an existing local account
by email are covered too, as is the outbound guard still applying mid-flow.

This surfaced a real defect: `BlockedAddressError` was being swallowed by the
broad `except Exception` around the token exchange and re-raised as a generic
`SSOError`, losing both the cause and the `blocked_address` code. It now
propagates.

### Audit chaining detected tampering but nothing held the head · **closed**

Chaining proves *internal consistency*. An attacker with database write access
can edit an entry, recompute every hash after it, and leave a chain that
verifies perfectly — `verify_chain` would report `valid: true`.

What they cannot do is reach back and change a hash the operator already shipped
elsewhere. `AuditService.anchor_chain` publishes the head sequence and hash to
the structured log stream (at `warning`, so it survives log levels that drop
`info`) and dispatches an `audit.chain_anchor` webhook. A recurring job runs it
hourly — frequent enough to bound how much could be rewritten unnoticed, rare
enough to be invisible on an idle server.

`test_an_anchor_detects_a_rewritten_chain` demonstrates exactly this: it rewrites
history, confirms `verify_chain` still returns `valid: true`, and shows the head
hash no longer matches the anchor.

### The Docker socket is root-equivalent · **inherent; mitigation added**

This cannot be "fixed" — CyberForge manages containers, so it needs container
management. What can be reduced is the surface.

`docker compose --profile hardened up -d` adds a socket proxy that exposes only
the daemon endpoints the platform uses (containers, images, networks, volumes,
info, and exec only when enabled) and denies the rest explicitly: no build, no
commit, no swarm, no secrets, no plugin load. Point the backend at it with
`CYBERFORGE_DOCKER_HOST=tcp://docker-proxy:2375`.

The proxy holds the real socket, so it becomes the trust boundary rather than
removing one. It reduces blast radius; it does not eliminate it, and the compose
comment says so.

---

## Found later, by running it — see `FIRST_RUN_REPORT.md`

Two items from the first real installation belong here rather than in that
report alone.

### The audit chain raised false tamper alarms · **medium** · fixed

Sequence allocation read the chain head with an unlocked `SELECT`, so two
overlapping requests both claimed the same number and forked the chain.
`verify_chain` then reported that an entry "has been modified or removed" — an
accusation of tampering caused by ordinary concurrent load. A live trial produced
13 collisions in under a minute.

This is the failure mode that matters most for an integrity mechanism: not that
it missed something, but that it cried wolf until nobody listened. Allocation now
takes a transaction-scoped advisory lock, and `verify_chain` names a fork as a
fork (ADR-0045).

### A failed install left a publicly known signing key · **high** · fixed

`install.ps1` copied `.env.example` into place *before* substituting secrets. Its
secret generator then threw on Windows PowerShell 5.1, leaving behind a
complete-looking `.env` carrying
`CYBERFORGE_SECRET_KEY=dev-only-insecure-secret-key-change-me-...` and
`CYBERFORGE_BOOTSTRAP_ADMIN_PASSWORD=ChangeMe!2024`. The script's own idempotence
check would then honour that file on the next run and start the stack with both.

A crash had become a silent security failure. Both installers now substitute in
memory and write `.env` only once every value is in place.

---

## A test-suite defect found along the way

Six lifecycle tests began failing once enough other tests ran before them. The
cause was not the new code: `_check_capacity` refuses to start a lab when the
host is low on memory — correct behaviour — and the tests were reading *real*
host memory. The suite passed or failed according to how much RAM the machine
happened to have free at that moment.

An autouse fixture now gives the resource monitor a fixed, generous view.
Tests that want the refusal path override it themselves. A suite whose result
depends on the developer's machine is not evidence of anything.
