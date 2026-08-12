# Enterprise features

Everything here is **off by default and starts empty**. A deployment that uses
none of it behaves exactly as v1 did. Each section says what the feature is,
what it costs, and where it stops.

---

## Multi-factor authentication

TOTP (RFC 6238), compatible with any authenticator app.

**Enrolment is two-phase.** `POST /auth/mfa/enrol` creates an *unconfirmed*
method and returns the secret, an `otpauth://` provisioning URI and ten recovery
codes — once. The method satisfies no challenge until
`POST /auth/mfa/confirm` succeeds with a working code. A user who mis-scans the
QR code is therefore never locked out.

**Sign-in.** Once enrolled, `POST /auth/login` requires `mfa_code`. Omitting it
returns `401` with code `mfa_required`; a wrong code returns `mfa_invalid`. A
wrong *password* still returns `invalid_credentials` — the second factor is
checked only after the password is known good, so the response cannot be used to
discover which accounts have MFA enabled.

**Replay is closed.** A TOTP code is valid for its whole 30-second step. The
last accepted counter is stored per method and re-use of it is rejected.

**Recovery codes** are hashed, single-use, and their use is logged at `warning`
and audited. Regenerating invalidates the entire previous set.

| Setting | Default | Effect |
| --- | --- | --- |
| `CYBERFORGE_MFA_ENFORCE_FOR_ADMINS` | `false` | Administrators must enrol |
| `CYBERFORGE_MFA_REQUIRED_GLOBALLY` | `false` | Everyone must enrol |

**Break-glass.** Accounts flagged `is_break_glass` are exempt from policy
(ADR-0036). Without an exemption, a misconfigured IdP or a lost phone with no
recovery codes left locks every operator out simultaneously. Their use is
audited.

**Lost authenticator with no codes left.** An administrator resets it:

```
DELETE /api/v1/auth/mfa/users/{user_id}
```

Recorded in the audit trail against the administrator who did it.

---

## Single sign-on (OIDC)

Authorization-code flow with PKCE. The transient values (state, nonce, code
verifier) are held server-side in the cache for 10 minutes rather than in a
cookie — keeping the verifier out of the browser is the point of PKCE.

```
POST /api/v1/admin/identity-providers
{
  "slug": "okta",
  "name": "Okta",
  "issuer": "https://example.okta.com",
  "client_id": "0oa...",
  "client_secret": "...",
  "role_mapping": {"groups": {"cyberforge-admins": "administrator"}},
  "default_role": "student",
  "allowed_domains": ["example.com"]
}
```

The client secret is encrypted at rest (ADR-0034) and never returned by any
endpoint. Providers are created **disabled**; test discovery first:

```
POST /api/v1/admin/identity-providers/{id}/test
```

which reports the resolved endpoints and the exact redirect URI to register with
the provider.

- The ID token is verified against the provider's JWKS: signature, issuer,
  audience, expiry and nonce.
- `userinfo` is merged over the ID token's claims, because group claims are
  frequently absent from the token itself.
- `auto_provision` creates users on first sign-in; `allowed_domains` restricts
  which email domains may do so.
- Issuers must be HTTPS. `http://localhost` is permitted for development only.

---

## Teams and quotas

A team is a group sharing a resource budget. It is **not a tenant** — teams
share one deployment and one database scope (ADR-0021).

Limits resolve **per field**: user override → team → global default. `0` means
unlimited. `GET /quotas/me` reports the effective limit, current usage, and
which scope each limit came from.

A team quota applies to each member individually, not as a shared pool: a pool
would let one member starve the rest. Multi-team users resolve against their
**oldest** membership — picking the most permissive team would let anyone raise
their own ceiling by joining a generous one (ADR-0041).

| Setting | Default |
| --- | --- |
| `CYBERFORGE_QUOTA_MAX_LABS_PER_USER` | `0` (unlimited) |
| `CYBERFORGE_QUOTA_MAX_RUNNING_LABS_PER_USER` | `0` |
| `CYBERFORGE_QUOTA_MAX_MEMORY_MB_PER_USER` | `0` |
| `CYBERFORGE_QUOTA_MAX_STORAGE_MB_PER_USER` | `0` |

---

## Custom roles

Additive only. Effective permissions are the union of the built-in role and
every active custom-role grant (ADR-0040) — custom roles can grant, never
revoke.

```
POST /api/v1/roles/custom       {"name": "Lab Builder", "permissions": ["lab:create", "lab:delete"]}
POST /api/v1/users/{id}/roles   {"role_id": "...", "expires_at": "...", "reason": "incident 4412"}
GET  /api/v1/users/{id}/effective-permissions
```

`expires_at` supports just-in-time elevation: the grant lapses on its own and
the reason is in the audit trail. Expired grants are purged by the retention
job.

Unknown permission strings are **rejected at write time** (a typo would create a
role that silently grants nothing) but **ignored at resolution time** (removing
a permission from the code must not break sign-in for a user still holding it).

---

## Webhooks

Outbound HTTP delivery of platform events, signed with HMAC-SHA256.

```
POST /api/v1/webhooks   {"name": "SIEM", "url": "https://siem/hook", "events": ["lab.started"]}
```

The signing secret is returned **once**, in that response. Verify it:

```
signature = HMAC_SHA256(secret, f"{timestamp}.{raw_body}")
```

sent as `X-CyberForge-Signature: sha256=<hex>` with `X-CyberForge-Timestamp` and
`X-CyberForge-Event`. Compare in constant time and reject stale timestamps — the
timestamp is inside the signed material specifically so a captured delivery
cannot be replayed later.

Delivery goes through the job queue, so a slow receiver never blocks a request.
Failures retry with backoff; a webhook that fails
`CYBERFORGE_WEBHOOK_FAILURE_THRESHOLD` times consecutively (default 20) is
auto-disabled, because a dead endpoint would otherwise generate unbounded retry
work forever. Re-enabling clears the failure counter.

`GET /api/v1/webhooks/events` lists the catalogue.

---

## Background jobs

PostgreSQL-backed rather than broker-backed (ADR-0037), so Redis stays optional.

- Claimed with `SELECT ... FOR UPDATE SKIP LOCKED`; multiple workers are safe.
- Leases mean a crashed worker's jobs are reclaimed rather than stuck.
- A dedupe key collapses duplicate work.
- Retries use exponential backoff with jitter; exhausted jobs land in `dead`.
- **Handlers are idempotent** — delivery is at-least-once (ADR-0038).

Recurring work, scheduled at startup:

| Job | Interval | What it does |
| --- | --- | --- |
| `lab.auto_sleep` | 5 min | Sleeps labs idle past their threshold |
| `maintenance.reconcile_labs` | 10 min | Refreshes lab state from Docker |
| `maintenance.retention` | 1 hour | Prunes expired tokens, notifications, samples, deliveries, finished jobs and lapsed role grants |

Audit logs are deliberately absent from retention: they are append-only and
never auto-deleted (ADR-0016).

By default the worker runs in-process. For a separate worker:

```bash
docker compose --profile worker up -d      # with CYBERFORGE_JOBS_RUN_IN_API=false
python -m app.cli worker                   # or directly
python -m app.cli worker --once            # one batch, e.g. from cron
```

With more than one API replica, prefer a dedicated worker: every replica would
otherwise poll the queue. That is *correct* — claims are atomic — but wasteful.

---

## Container image scanning

Uses Trivy when installed; otherwise records `unavailable` rather than failing,
so scanning stays advisory.

```
POST /api/v1/scans        {"reference": "nginx:1.27-alpine"}
POST /api/v1/scans/async  # queue it instead
```

Results are cached per reference for `CYBERFORGE_IMAGE_SCAN_CACHE_HOURS`
(default 24) — scanning is slow and the answer does not change for the same
digest.

Setting `CYBERFORGE_IMAGE_SCAN_BLOCK_SEVERITY=critical` refuses to start a lab
whose image carries a vulnerability at or above that severity. Empty (the
default) makes results advisory.

---

## The pen-testing domain

What separates a lab platform from a pen-testing platform: a lab gives you
somewhere to work, an engagement gives that work structure.

**Engagement** — a scoped body of testing work: client, type, methodology,
in-scope and explicitly out-of-scope lists, rules of engagement, a window.
Recording exclusions matters as much as inclusions: it is the record that
testing stayed within authorisation.

Status flows `draft → scoping → active → reporting → complete`, or `cancelled`.
**Completing with open findings is refused** — they are either real and belong
in the report, or they should be explicitly triaged as accepted risk, a false
positive or a duplicate first.

**Targets** — assets under test. Link `lab_id` to the lab that emulates the
asset, so findings stay reproducible after the engagement ends.

**Findings** — referenced sequentially per engagement (`F-001`, `F-002`), which
is what a report cites. Shaped like a real assessment finding: severity, CVSS
vector and score, status, summary, reproduction, impact, remediation, CWE / CVE
/ OWASP references, affected components.

CVSS v3.1 base scores are computed **locally** from the vector — no network
call, so this works air-gapped:

```
POST /api/v1/cvss/score   {"vector": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"}
→ {"score": 9.8, "severity": "critical"}
```

`severity` is stored separately from `cvss_score` on purpose: findings without a
vector (process issues, informational notes) still need to sort and filter.

**Retest** is a distinct step from remediation. "We fixed it" and "we confirmed
the fix" are different claims and a report should not conflate them. A failed
retest reopens the finding.

**Evidence** — either inline text (a request/response pair, a command
transcript) or an uploaded artefact via object storage. Both are common in a
real assessment, so both are first-class. Artefacts carry a SHA-256 checksum for
chain of custody.

**Statistics** — `risk_score` weights findings by severity (critical 10, high 6,
medium 3, low 1, info 0) so one critical is not washed out by a dozen
informational notes. The frontend uses the same weights, so the two cannot
disagree.

---

## Audit integrity

Every audit entry carries a sequence number and a hash of its content plus its
predecessor's hash.

```
GET /api/v1/audit/verify
```

recomputes the chain and reports the first break. This **detects** tampering; it
does not prevent it (ADR-0039). An attacker with write access to the database
can rewrite the whole chain and leave it consistent — export entries off-host if
you need tamper *resistance*.

---

## Distributed tracing

Off by default; all OpenTelemetry imports are lazy, so a deployment with tracing
disabled pays nothing for it.

```bash
pip install 'cyberforge-backend[tracing]'
CYBERFORGE_TRACING_ENABLED=true
CYBERFORGE_OTLP_ENDPOINT=http://tempo:4318/v1/traces
```

Spans cover the HTTP request, the database calls beneath it and the Docker
operations a lifecycle action performs — which is where time actually goes.
Sampling is `ParentBased`, so a trace stays whole rather than developing holes.

Failures here are never fatal: an unreachable collector must not stop the
platform serving requests.
