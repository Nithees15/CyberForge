# Database

PostgreSQL 16, SQLAlchemy 2.0 (async, fully typed), Alembic migrations.

**20 tables.** Verified against a live PostgreSQL: the initial migration applies
cleanly and `alembic check` reports no drift from the models.

---

## Conventions

**UUID primary keys.** Identifiers can be generated client-side, survive
export/import across installations without collision, and do not leak row counts.

**Timestamps are UTC, always.** All timestamp columns use `UtcDateTime`, a
`TypeDecorator` that coerces to UTC on write and attaches UTC on read (ADR-0027).
PostgreSQL's `TIMESTAMPTZ` round-trips correctly; SQLite has no timezone concept
and would otherwise hand back naive values, producing
`can't compare offset-naive and offset-aware datetimes` far from the cause.

**Portable column types (ADR-0003).** No PostgreSQL-only type appears in a model:

| Need | Type used | PostgreSQL | SQLite |
| ---- | --------- | ---------- | ------ |
| UUID | `sa.Uuid(as_uuid=True)` | `UUID` | `CHAR(32)` |
| JSON | `sa.JSON().with_variant(JSONB, "postgresql")` | `JSONB` | `JSON` |
| Timestamp | `UtcDateTime` | `TIMESTAMPTZ` | `DATETIME` (UTC-normalised) |
| IP / CIDR | `String` + Pydantic validation | `VARCHAR` | `VARCHAR` |

This is what lets the whole test suite run on in-memory SQLite. The cost is no
server-side `INET` operators; subnet-overlap checking is done in Python with
`ipaddress` instead.

**Deterministic constraint names.** A naming convention is set on the metadata.
Without it, Alembic cannot reliably emit `DROP CONSTRAINT` for unnamed
constraints and SQLite batch migrations fail outright.

**Soft delete where recovery matters (ADR-0016).**

| Soft-deleted (`deleted_at`) | Hard-deleted |
| --------------------------- | ------------ |
| Users, Labs, Snapshots, Networks, Reports, Plugins, Lab templates, Storage objects | Refresh tokens, Audit logs*, Notifications, Resource samples, Firewall rules |

\* Audit logs are append-only: never updated, never deleted through the API.
Refresh tokens must genuinely vanish — a revoked token still on disk is an
unnecessary liability.

---

## Schema

```
                          ┌──────────────┐
                          │    users     │
                          └──────┬───────┘
        ┌────────────┬───────────┼───────────┬──────────────┐
        │            │           │           │              │
        ▼            ▼           ▼           ▼              ▼
┌──────────────┐ ┌────────┐ ┌────────┐ ┌──────────┐ ┌───────────────┐
│refresh_tokens│ │api_keys│ │  labs  │ │notificat.│ │  audit_logs   │
└──────────────┘ └────────┘ └───┬────┘ └──────────┘ └───────────────┘
                                │
        ┌───────────┬───────────┼───────────┬────────────┐
        ▼           ▼           ▼           ▼            ▼
┌──────────────┐ ┌─────────┐ ┌────────┐ ┌────────┐ ┌──────────────┐
│lab_services  │ │snapshots│ │networks│ │reports │ │storage_objects│
└──────────────┘ └─────────┘ └───┬────┘ └────────┘ └──────────────┘
                                 ▼
                        ┌────────────────┐
                        │ firewall_rules │
                        └────────────────┘

  labs ◄──── lab_tags ────► tags          (many-to-many)
  labs ◄─ lab_favorites ─► users          (many-to-many)
  labs ────► lab_templates                (nullable FK)

  Standalone: system_settings, resource_samples, plugins, activities
```

### Identity

**`users`** — email and username unique and case-insensitively matched;
`hashed_password` (Argon2id); `role` as a string, because the role→permission
matrix is code, not data (ADR-0007); `failed_login_count` and `locked_until` for
brute-force protection; `preferences` JSON for UI state.

**`refresh_tokens`** — `token_hash` (SHA-256, unique — raw tokens are never
stored), `family_id` grouping every token from one login, `used_at`,
`revoked_at`, `revoked_reason`, and `replaced_by_id` forming an audit chain. The
family is what makes theft detection work (ADR-0005).

**`api_keys`** — `prefix` (identifiable in logs) plus `key_hash`. The full key is
shown once.

### Labs

**`labs`** — unique `slug`; `status` driving the state machine; `status_message`
explaining an error state; `visibility` (private/shared/public); owner FK;
optional `template_id` and `cloned_from_id`; resource budget; lifecycle
timestamps; `revision` as an optimistic-concurrency counter; `config` JSON.

**`lab_services`** — one container per row. Declarative desired state (image,
command, env, ports, volumes, networks, capabilities, healthcheck, limits) plus
last-observed actual state (`container_id`, `state`, `health`, `last_exit_code`).
Keeping both is what lets reconciliation detect drift.

**`snapshots`** — `manifest` JSON recording exactly what was captured, including
`captures_volume_data: false` so a restore can never over-promise;
`lab_status_at_capture`; `restore_count`.

**`lab_templates`** — `spec` JSON holding exactly the body `POST /labs` accepts,
so instantiating a template is a pure data operation. `source_plugin` attributes
plugin-contributed templates so they can be removed wholesale on plugin update.

### Networking

**`networks`** — unique name, driver, CIDR fields as validated strings,
`internal` (the primary isolation mechanism), and `docker_network_id` linking to
the real Docker object once provisioned.

**`firewall_rules`** — direction, action, protocol, CIDRs, port range, priority,
and **`enforcement`**: `docker_internal` (genuinely enforced by network
isolation) or `advisory` (recorded and displayed, not packet-filtered). That
column exists so the UI never implies a guarantee the platform does not make
(ADR-0024).

### Observability

**`audit_logs`** — append-only. Actor identity is stored both as a nullable FK
*and* as denormalised `actor_username` / `actor_role`, so the trail stays
meaningful after an account is deleted.

**`activities`** — the dashboard's human-readable feed. Presentation data,
prunable, deliberately separate from the audit trail.

**`resource_samples`** — only written when history is enabled. Append-heavy and
retention-trimmed, so it is deliberately index-light.

---

## Indexes

Every index exists for a specific query, not speculatively.

| Index | Serves |
| ----- | ------ |
| `ix_labs_owner_status` | "my labs, filtered by status" — the default list view |
| `ix_labs_status_deleted` | Dashboard status counts |
| `ix_labs_category_difficulty` | Catalogue filtering |
| `ix_refresh_tokens_family` | Family revocation on theft detection |
| `ix_refresh_tokens_user_active` | Listing a user's active sessions |
| `ix_audit_logs_actor_created` | "what did this user do" |
| `ix_audit_logs_action_created` | "who did this action" |
| `ix_audit_logs_resource` | Resource history on a detail page |
| `ix_snapshots_lab_created` | A lab's snapshot list, newest first |
| `ix_storage_objects_kind_created` | Storage page, filtered by classification |
| `ix_notifications_user_read` | The unread badge, on every page load |

Unique constraints: `users.email`, `users.username`, `labs.slug`, `networks.name`,
`tags.name`, `plugins.slug`, `lab_templates.slug`,
`refresh_tokens.token_hash`, `(lab_id, name)` on both `lab_services` and
`snapshots`, `(bucket, object_key)` on `storage_objects`.

---

## Migrations

```bash
cd apps/backend

alembic upgrade head                              # apply
alembic revision --autogenerate -m "add x"        # generate after a model change
alembic check                                     # fail if models and DB disagree
alembic downgrade -1                              # roll back one
alembic upgrade head --sql > migration.sql        # review the DDL first
```

`alembic/env.py` reads the URL from application settings, so migrations, the API
and the tests can never point at different databases.

**Always read an autogenerated migration before committing it.** Autogenerate is
good at additive changes and unreliable about renames — it will happily emit a
drop-and-create that loses data where you meant a rename.

`alembic check` is worth running in CI: it fails when models and migrations have
drifted, which is otherwise only discovered at deploy time.

Migrations run automatically on container start (`docker/backend/entrypoint.sh`),
which is what makes `docker compose up` sufficient with no manual step. That is
safe with a single backend replica; multi-replica deployments should run
`alembic upgrade head` as a one-shot job instead — see
[DEPLOYMENT.md](DEPLOYMENT.md).

---

## Connection pooling

Deliberately small (ADR-0025): `pool_size=5`, `max_overflow=5`, 30 minute recycle.
Idle memory matters more than peak concurrency for a single-operator platform.

`statement_cache_size=0` is set on asyncpg. It keeps the client compatible with
PgBouncer in transaction-pooling mode and trims per-connection memory.

JSON columns use a serialiser with `default=str`, because several of them
legitimately hold datetimes, UUIDs and enums (snapshot manifests, audit context).
The stdlib encoder rejects those, and the failure surfaces as an opaque
`StatementError` at flush time rather than at the call site.
