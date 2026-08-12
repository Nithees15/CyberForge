# Development

## Requirements

Python 3.11+, Node 20+, Docker. That is all — the backend test suite needs no
running services.

## Setup

```bash
git clone <repo> cyberforge && cd cyberforge
cp .env.example .env

# Backend
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -e "apps/backend[dev]" -e sdk/python

# Frontend
npm install
```

`sdk/python` must be installed too — plugins import `cyberforge_sdk`, and without
it the example plugin fails to load with a clear but avoidable error.

## Running

```bash
# Infrastructure only
docker compose up -d postgres redis minio

# Backend (terminal 1)
cd apps/backend
alembic upgrade head
uvicorn app.main:app --reload --port 8000

# Frontend (terminal 2)
npm run dev                          # http://localhost:5173
```

The Vite dev server proxies `/api` to `localhost:8000`, mirroring what nginx does
in production — so the browser sees one origin in both environments and cookie
behaviour is identical.

Sign in with the bootstrap administrator from your `.env`.

### Optional: seed demo content

```bash
cd apps/backend
python -m app.cli seed --demo        # example labs and tags
```

Structural data (admin, built-in templates, default settings) is created
automatically on every boot and is idempotent. Demo content is opt-in
(ADR-0026), so a fresh install is clean.

---

## Tests

```bash
# Backend — 335 tests, ~35s, no external services
cd apps/backend
pytest                               # everything
pytest -m unit                       # fast, pure logic
pytest -m integration                # touches the database
pytest -m api                        # HTTP through the ASGI app
pytest --cov=app --cov-report=html   # coverage
pytest -k "lifecycle" -v             # by name

# Frontend — 54 tests
npm run test --workspace @cyberforge/frontend
npm run test:coverage --workspace @cyberforge/frontend
```

The backend suite runs on in-memory SQLite with a fake Docker adapter and a temp
filesystem storage backend, so it is hermetic and works offline. See
[TESTING.md](TESTING.md).

---

## Quality gates

```bash
# Backend
ruff check apps/backend               # lint (includes bandit security rules)
ruff format apps/backend              # format
mypy apps/backend/app                 # strict type checking

# Frontend
npm run typecheck --workspace @cyberforge/frontend
npm run lint --workspace @cyberforge/frontend
npm run format
```

---

## The CLI

```bash
cd apps/backend

python -m app.cli --help
python -m app.cli bootstrap                 # idempotent structural seed
python -m app.cli seed --demo               # + example content
python -m app.cli create-admin --username alice --email alice@lab.local
python -m app.cli reset-password alice      # also revokes their sessions
python -m app.cli health                    # dependency health as JSON
python -m app.cli routes                    # every registered route
python -m app.cli openapi -o openapi.json   # dump the schema
python -m app.cli plugins                   # what is on disk, and whether valid
python -m app.cli purge-tokens              # delete expired refresh tokens
python -m app.cli purge-storage             # delete expired objects
```

---

## Common tasks

### Add an endpoint

1. Schemas in `app/schemas/` — `*Create`/`*Update` extend `StrictSchemaBase`
   (unknown fields rejected); responses extend `SchemaBase`.
2. Repository method in `app/repositories/` if a new query is needed.
3. Service method in `app/services/` — the business rule and the audit call.
4. Endpoint in `app/api/v1/endpoints/` — thin: validate, call, serialise.
5. Add the permission to `app/core/permissions.py` and the role matrix.
6. Tests: unit for the rule, API for the contract.
7. TypeScript types in `packages/shared-types/src/index.ts`, hook in
   `apps/frontend/src/hooks/`.

### Change the schema

```bash
# 1. Edit the model in app/models/
# 2. Generate — needs a live PostgreSQL
cd apps/backend
alembic revision --autogenerate -m "add lab priority"

# 3. READ THE GENERATED FILE. Autogenerate is good at additive changes and
#    unreliable about renames — it will emit drop-and-create where you meant
#    a rename, losing data.

# 4. Apply and verify
alembic upgrade head
alembic check                        # must report no drift
pytest
```

### Add a permission

```python
# app/core/permissions.py
class Permission(StrEnum):
    LAB_EXPORT = "lab:export"        # add here

_RESEARCHER = _STUDENT | { Permission.LAB_EXPORT }   # grant to roles
```

`test_permissions.py` asserts the role hierarchy stays monotonic, so a grant that
breaks it fails immediately.

### Write a plugin

Copy `plugins/hello-cyberforge/`. See [PLUGINS.md](PLUGINS.md).

---

## Debugging

### The backend will not start

```bash
python -m app.cli health              # which dependency is down
docker compose ps
docker compose logs postgres
cd apps/backend && alembic current    # migrations applied?
```

`bootstrap_failed` in the logs almost always means migrations have not run.

### Docker integration is not working

`GET /api/v1/docker/info` returns `available: false` plus `server_error`.

- Is the daemon running?
- Is the socket mounted (`docker compose config | grep docker.sock`)?
- On **Windows**, the Unix socket does not exist — the default switches to
  `npipe:////./pipe/docker_engine` automatically, but an explicit
  `CYBERFORGE_DOCKER_HOST` overrides it.
- Permission denied on Linux? `DOCKER_GID` must match your host's docker group:
  `getent group docker | cut -d: -f3`.

### Sessions drop unexpectedly

Usually concurrent refreshes tripping the reuse detector. Check for
`auth.refresh_reuse_detected` in `GET /api/v1/audit`. A client must deduplicate
refreshes — see `lib/api-client.ts`.

### Async pitfalls

```
MissingGreenlet: greenlet_spawn has not been called
```

A lazy relationship load in async context. Eager-load it (`selectinload`) or
resolve the related objects before constructing the parent. Assigning to a
`selectin` collection on a freshly-flushed row also triggers this — pass the
collection to the constructor instead.

```
can't compare offset-naive and offset-aware datetimes
```

Should not happen: all timestamp columns use `UtcDateTime` (ADR-0027). If you
see it, a raw `datetime.utcnow()` has crept in somewhere — use `app.db.base.utcnow()`.

### A test passes alone but fails in the suite

Shared singleton state. `set_docker_adapter`, `set_storage_backend` and
`configure_session_factory` are all reset by fixtures; if you add a new global,
add a fixture that resets it too.

---

## Performance notes

- **Never lazy-load in a loop.** Use `selectinload` — one extra query per
  relation instead of N.
- **Paginate everything.** `BaseRepository.paginate` handles the envelope.
- **Watch metric cardinality.** Label by route template, never by raw path.
- **Docker calls are slow.** They already run in a thread pool; do not call the
  engine inside a loop over labs.
- **The frontend polls only while visible.** `refetchIntervalInBackground: false`
  everywhere — polling a hidden tab burns CPU for a screen nobody is looking at.

---

## Project conventions

Full detail in [CODING_STANDARDS.md](CODING_STANDARDS.md). The short version:

- Comments explain **why**, never what. If a comment restates the code, delete it.
- Strict typing on both sides. `mypy --strict`, TypeScript `strict` plus
  `noUncheckedIndexedAccess`.
- No business logic in endpoints, no SQL in services.
- Every ambiguity resolved during a build gets an ADR in
  [DECISIONS.md](DECISIONS.md).
- Be honest in the API and the UI about what is scaffolded versus finished.
