# Roadmap

Where CyberForge is, what comes next, and what it deliberately will not do.

---

## v1.0 — shipped

Working and verified end to end:

- Authentication with rotating, theft-detecting refresh tokens
- Five-role RBAC with ownership as a second layer
- Lab CRUD, a server-enforced lifecycle state machine, clone, import/export
- Docker integration with a graceful null fallback
- Virtual networks with real isolation and topology visualisation
- Snapshots (definition scope) with safety snapshots on restore
- Object storage with a filesystem fallback
- Reports in Markdown, HTML and JSON from one document model
- A plugin system with a Python and TypeScript SDK
- Prometheus metrics, a Grafana dashboard, Loki log shipping
- An append-only audit trail
- A responsive dark/light SPA with a command palette
- 389 tests; ~120 MB idle backend RSS

---

## v1.1 — completing what is scaffolded

Ordered by value over effort. These finish things v1 deliberately stopped short
of rather than shipping half-built.

### Volume-content snapshots

**The most-requested gap.** Snapshots capture the lab definition; they do not
capture volume contents, and the manifest says so
(`captures_volume_data: false`).

Approach: stream `tar` from each volume via a helper container, store the archive
in MinIO, record checksums per volume in the manifest, and restore by streaming
back. Needs incremental support to stay practical, and a size guard so a runaway
volume cannot fill the disk.

### Interactive container shell

v1 ships non-interactive `exec` only (ADR-0023). A WebSocket exec bridge is a
significant RCE surface, and a broken terminal is worse than none.

Needs: a WebSocket endpoint with per-message authorisation, an xterm.js frontend,
session recording into the audit trail, an idle timeout, and the same
administrator-only gate `exec` already has.

### Auto-sleep enforcement

`auto_sleep_minutes` is stored, surfaced and honoured by the data model, but
nothing acts on it — there is no background scheduler by design (ADR-0009).

Approach: an opt-in periodic task, off by default, that sleeps idle labs and
notifies the owner. `LabRepository.list_idle_candidates()` already exists.

### Lab service editing in the UI

The API supports adding, updating and removing services. The UI shows them
read-only; editing currently requires the API.

### Firewall rule enforcement

Rules on routed networks are `advisory` (ADR-0024). Genuine per-port filtering
needs either an `iptables` sidecar (Linux-only) or per-service network policies.

Whatever ships must keep the `enforcement` field honest about which rules are
real on the current platform.

### Real-time updates

Lifecycle progress is polled. A WebSocket or SSE channel would make lab starts,
container state changes and notifications live, and would remove most polling.

---

## v1.2 — depth

- **Lab sharing and assignment** — assign labs to a cohort; per-user progress.
- **Richer templates** — parameterised templates with prompted variables.
- **Scheduled snapshots** — retention policies and automatic capture.
- **Multi-host** — manage Docker engines on more than one machine. Significant:
  the Docker adapter is already an interface, but scheduling and network
  federation are new problems.
- **API keys as a first-class auth path** — the model and endpoints exist;
  authenticating *with* one is not wired up yet.
- **Plugin marketplace over a local catalogue file** — still no remote server
  (ADR-0013), but a signed local catalogue would allow curated bundles.

---

## v2.0 — AI

**Nothing AI-related ships before v2.0.** v1 contains zero AI: no LLM client, no
embeddings, no vector store, no RAG, no agents, no speech or vision. The seam is
designed (ADR-0018) — Protocols in `app/services/ai/interfaces.py`, a capability
registry, and a discovery endpoint reporting `enabled: false`.

Planned, in dependency order:

1. **Ollama provider** — local inference only. A local-first platform must not
   ship a default that sends lab data to a third party.
2. **Embeddings and vector search** — pgvector, since PostgreSQL is already a
   hard dependency and adding a second datastore is not justified.
3. **RAG over lab content** — answers grounded in your own notes, reports and
   documentation, with citations.
4. **Lab assistant** — conversational help scoped to the current lab.
5. **Agents** — multi-step tasks against the API. Would run with a *scoped
   subset* of the caller's permissions, never more, and every tool invocation
   would be written to the same audit trail as a human action.

Constraints that will hold whatever gets built:

- Off by default.
- Local inference by default; any remote provider is explicit opt-in with a
  clear statement of what leaves the machine.
- No AI action bypasses RBAC or the audit trail.
- The UI hides AI entirely when it is disabled — no dead controls.

---

## Not planned

Stated so nobody builds toward them by accident.

| Not planned | Why |
| ----------- | --- |
| **SaaS / hosted CyberForge** | Local-first is the product, not a limitation |
| **Multi-tenancy** | Single-operator by design. RBAC separates roles, not tenants. Retrofitting tenancy touches every query |
| **Kubernetes orchestration** | The target is one workstation. K8s solves a problem this does not have |
| **A plugin sandbox** | Meaningful isolation means a subprocess or WASM boundary and a serialised API. That is a different architecture. v1 states plainly that plugins are trusted |
| **A large built-in content library in the platform** | Content stays separate from the platform: the lab machines and their catalog live in `labs/`, versioned and published on their own (see "The lab catalog" below), and plugins can add more |
| **Windows-container labs** | Docker's Windows-container support is a different execution model and would fragment the lab format |
| **Telemetry** | Never. Nothing is sent anywhere |

---

## Known limitations in v1

Known gaps, kept here so they are visible:

| Limitation | Impact | Addressed in |
| ---------- | ------ | ------------ |
| Snapshots do not capture volume data | Restores reinstate definitions only | v1.1 |
| Disabling a plugin cannot unmount its routes | Endpoints live until restart; reported honestly | Needs an upstream ASGI capability |
| Firewall rules on routed networks are advisory | Only `internal` isolation is enforced | v1.1 |
| In-memory rate limiting is per-process | Run Redis for multi-worker | Documented |
| Interactive terminals are off by default | Turn on `CYBERFORGE_TERMINAL_ENABLED` (and exec) in `.env`; Compose now passes it through | Done (opt-in) |
| Auto-sleep is not enforced | The setting is stored but inert | v1.1 |
| Lab services are read-only in the UI | Editing needs the API | v1.1 |
| API-key authentication is not wired up | Keys can be created but not used to authenticate | v1.2 |

---

## The lab catalog (for Pragmo and CyberForge)

Started December 2026, with Pragmo's Cybersecurity section as the first consumer
(`docs/PRAGMO-INTEGRATION.md`).

- **Done:** `labs/machines` (web-basic, privesc-suid, ad-samba, player-kali), `labs/specs` in the schema
  Pragmo runs, and the `labs` workflow, which builds every machine for amd64 and arm64, pushes it to
  ghcr.io, smoke-tests it with Pragmo's isolation and publishes `catalog.json` with digests (attached to
  `labs-v*` releases).
- **Done:** every port the stack publishes binds to `127.0.0.1` by default (`BIND_ADDRESS`).
- **Next:** the 50–70 machines the courses need, built with the courses that use them; real success
  checks per objective in the platform's own catalog; CI that runs `docker compose up`.

---

## Contributing to the roadmap

Open an issue describing the problem before the solution. The most useful
contributions right now are the v1.1 items, because each one closes a gap the
platform already acknowledges in its own API responses.
