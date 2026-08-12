# Project structure

```
cyberforge/
├── apps/
│   ├── backend/          FastAPI application
│   └── frontend/         React SPA
├── packages/
│   └── shared-types/     TypeScript types shared across the monorepo
├── sdk/
│   ├── python/           Plugin SDK for backend plugins
│   └── typescript/       Plugin SDK for frontend plugins
├── plugins/              Plugin drop-in directory
├── docker/               Dockerfiles and service configuration
├── docs/                 This documentation
├── scripts/              Developer helper scripts
├── tests/                Cross-cutting test notes
├── docker-compose.yml
├── .env.example
└── package.json          npm workspaces root
```

npm workspaces cover everything TypeScript; the backend is an independent
PEP-621 project (ADR-0001). No cross-language build tool is introduced — it
would add startup cost and complexity with no payoff at this size.

---

## `apps/backend/`

```
apps/backend/
├── app/
│   ├── main.py               App factory, lifespan, exception handlers, OpenAPI
│   ├── cli.py                Administrative CLI
│   │
│   ├── core/                 Cross-cutting. Imports nothing from layers above.
│   │   ├── config.py         Settings (pydantic-settings)
│   │   ├── security.py       Argon2 hashing, JWT, opaque tokens
│   │   ├── permissions.py    RBAC matrix
│   │   ├── errors.py         Error hierarchy → RFC 9457
│   │   ├── logging.py        structlog configuration
│   │   ├── middleware.py     Request context, security headers, CSRF, rate limit
│   │   ├── instrumentation.py Prometheus HTTP middleware
│   │   ├── metrics.py        Metric definitions
│   │   ├── cache.py          Redis + in-memory fallback
│   │   ├── rate_limit.py     Fixed-window limiter
│   │   └── pagination.py     Page params, sort allow-listing
│   │
│   ├── db/
│   │   ├── base.py           Declarative base, mixins, UtcDateTime
│   │   ├── session.py        Async engine, session dependency
│   │   ├── seed.py           Idempotent bootstrap + opt-in demo data
│   │   └── templates.py      Built-in lab templates
│   │
│   ├── models/               SQLAlchemy 2.0 models (20 tables)
│   ├── schemas/              Pydantic request/response contracts
│   ├── repositories/         All SQL
│   │
│   ├── services/             Business logic
│   │   ├── auth_service.py       Login, rotation, theft detection
│   │   ├── user_service.py       Accounts, privilege guards
│   │   ├── lab_service.py        CRUD, clone, import/export, templates
│   │   ├── lab_state.py          State machine (pure)
│   │   ├── lab_lifecycle.py      Start/stop/sleep/resume, reconciliation
│   │   ├── snapshot_service.py   Capture and restore
│   │   ├── network_service.py    Networks, firewall, topology
│   │   ├── container_service.py  Docker passthrough with lab context
│   │   ├── report_service.py     Document model + 3 renderers
│   │   ├── plugin_service.py     Registry and marketplace
│   │   ├── dashboard_service.py  Aggregation and health
│   │   ├── audit_service.py      Audit, activity, notifications
│   │   ├── resource_monitor.py   On-demand host sampling
│   │   ├── docker/               Adapter protocol, engine, null
│   │   ├── storage/              Backend protocol, S3, filesystem, service
│   │   └── ai/                   Interfaces only — no implementation
│   │
│   ├── api/
│   │   ├── deps.py           Auth, RBAC and service injection
│   │   └── v1/endpoints/     10 route modules
│   │
│   └── plugins/loader.py     Discovery, validation, dynamic loading
│
├── alembic/                  Migrations
├── tests/                    unit / integration / api
├── pyproject.toml
└── alembic.ini
```

### Layer rules

`api → services → repositories → models`, with `core` at the bottom importing
nothing above it.

Concretely:

- An endpoint never builds a query and never contains a business rule.
- A service never imports FastAPI types — that is what makes it unit-testable
  without an HTTP layer.
- `core/` never imports `models`, `services` or `api`, so configuration and
  security are usable from a script, a migration or a test.

### Why `lab_state.py` is separate from `lab_lifecycle.py`

`lab_state.py` is pure: no I/O, no database, no Docker. That makes every
transition exhaustively unit-testable with no fixtures, which is what turns "no
invalid state is reachable" into a verified property.

`lab_lifecycle.py` does the I/O. Keeping them apart means the rules can be
audited without reading the orchestration.

---

## `apps/frontend/`

```
apps/frontend/
├── src/
│   ├── main.tsx
│   ├── app/
│   │   ├── App.tsx           Providers, plugin host runtime
│   │   └── routes.tsx        Route table, lazy pages
│   │
│   ├── lib/
│   │   ├── api-client.ts     Transport, token refresh, CSRF, error shaping
│   │   ├── query-client.ts   TanStack Query configuration
│   │   ├── query-keys.ts     Every query key, spelled once
│   │   ├── stores.ts         Zustand: auth, theme, UI, toasts
│   │   └── utils.ts          Formatting and class-name helpers
│   │
│   ├── hooks/
│   │   ├── use-auth.ts       Session bootstrap, login, permissions
│   │   ├── use-labs.ts       Lab domain
│   │   └── use-platform.ts   Everything else
│   │
│   ├── components/
│   │   ├── ui/               Primitives (dependency-free)
│   │   ├── layout/           Shell, sidebar, topbar, palette, toaster, boundary
│   │   └── LabStatusBadge.tsx
│   │
│   ├── pages/                13 route components
│   └── styles/index.css      Tailwind v4 + design tokens
│
├── tests/setup.ts
├── vite.config.ts
└── tsconfig.json
```

### Key conventions

**Server state in TanStack Query, UI state in Zustand** (ADR-0014). The split is
strict — that is what stops cache and store drifting apart.

**Query keys in one file.** `queryKeys.labs.all` cascades to every lab list,
detail and snapshot query, so invalidation does not depend on anyone recalling a
key's shape.

**Design tokens in two layers** (ADR-0015). Components reference `bg-surface`,
never `bg-slate-900`. Retheming — including by a plugin — is a token change.

**UI primitives are dependency-free.** No Radix, no shadcn install step. The set
is small and well understood; owning it keeps the bundle and upgrade surface
small, and accessibility is built into each primitive rather than assumed.

**Pages are lazy-loaded**, so the initial bundle carries the shell and dashboard
rather than the whole application.

---

## `docker/`

```
docker/
├── backend/Dockerfile        Multi-stage; runtime has no compiler
├── backend/entrypoint.sh     Waits for PostgreSQL, applies migrations
├── frontend/Dockerfile       Build → nginx
├── frontend/nginx.conf       Static + API proxy + caching + headers
├── prometheus/prometheus.yml
├── prometheus/alerts.yml
├── grafana/provisioning/     Datasources and dashboard provider
├── grafana/dashboards/       Platform overview dashboard
├── loki/config.yml
└── promtail/config.yml
```

Migrations run from the entrypoint so `docker compose up` needs no manual step.
That is safe with one replica; the deployment guide documents the multi-replica
alternative rather than leaving it as a trap.

---

## `plugins/`

Drop-in directory, bind-mounted read-only into the backend.

```
plugins/hello-cyberforge/
├── cyberforge.plugin.json   Manifest
├── backend.py               Router + register(context)
└── README.md
```

The example exercises every extension point: routes, widget, page, theme and a
lab template.

---

## `packages/` and `sdk/`

| Package | Purpose |
| ------- | ------- |
| `packages/shared-types` | Types mirroring the Pydantic schemas, used by the frontend and the TS SDK |
| `sdk/python` | Facade over the stable subset of `app.*` that plugins may depend on |
| `sdk/typescript` | Host runtime types and helpers for frontend plugins |

The Python SDK exists so a plugin imports `cyberforge_sdk` rather than `app.*`.
That indirection is what lets the platform refactor internals without breaking
installed plugins.

Shared types are hand-maintained rather than generated: the OpenAPI schema is
available for anyone who prefers codegen, but a curated set produces far better
editor hints, and `npm run typecheck` catches drift immediately.

---

## Where to put a new thing

| Adding | Goes in |
| ------ | ------- |
| An endpoint | `app/api/v1/endpoints/` + schema + service + repository method |
| A business rule | `app/services/` |
| A query | `app/repositories/` |
| A table | `app/models/` + an Alembic revision |
| A permission | `app/core/permissions.py` (enum + role matrix) |
| Shared config | `app/core/config.py` + `.env.example` |
| A UI primitive | `apps/frontend/src/components/ui/` |
| A page | `apps/frontend/src/pages/` + `app/routes.tsx` + `layout/navigation.ts` |
| An API hook | `apps/frontend/src/hooks/` + a key in `lib/query-keys.ts` |
| A shared type | `packages/shared-types/src/index.ts` |
| A design token | `apps/frontend/src/styles/index.css` |
| A decision | `docs/DECISIONS.md` |
