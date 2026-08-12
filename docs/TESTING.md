# Testing

**389 tests: 335 backend, 54 frontend.** The backend suite runs in ~35 seconds
with no external services.

---

## Philosophy

A test is worth writing when it would catch a real regression. Three kinds earn
their place here:

1. **Pure-logic tests, exhaustively.** The lab state machine has no I/O, so every
   `(status, action)` pair is checked rather than a sample. That is what makes
   "no invalid state is reachable" a fact instead of an intention.
2. **Contract tests at the HTTP boundary.** Status codes, error `code` values and
   response shapes are what clients depend on.
3. **Tests for the properties that are easy to get wrong.** Refresh-token theft
   detection, permission denial, path traversal, soft-delete scoping, graceful
   degradation when Docker is absent.

What is deliberately *not* tested: getters, Pydantic's own validation machinery,
and framework behaviour. Those tests cost maintenance and catch nothing.

Several genuine bugs were found by this suite during the build — see the end of
this document.

---

## Running

```bash
cd apps/backend
pytest                                 # all 335
pytest -m unit                         # pure logic, fastest
pytest -m integration                  # touches the database
pytest -m api                          # HTTP through the ASGI app
pytest -k "refresh" -v                 # by name
pytest --cov=app --cov-report=html     # coverage → htmlcov/index.html
pytest -x --lf                         # stop on first failure, rerun last failures
```

```bash
npm run test --workspace @cyberforge/frontend
npm run test:coverage --workspace @cyberforge/frontend
```

---

## Backend

```
tests/
├── conftest.py                  fixtures: db, fakes, HTTP clients
├── unit/
│   ├── test_lab_state.py        state machine, exhaustive
│   ├── test_security.py         hashing, JWT, opaque tokens
│   ├── test_permissions.py      RBAC matrix and hierarchy
│   └── test_schemas.py          input validation
├── integration/
│   └── test_repositories.py     queries against a real database
└── api/
    ├── test_auth.py             login, rotation, theft detection, RBAC discovery
    ├── test_labs.py             CRUD, lifecycle, snapshots, import/export
    └── test_platform.py         health, system, docker, networks, storage, reports, plugins, AI
```

### Hermetic by construction

The suite runs on **in-memory SQLite** with a **fake Docker adapter** and a
**temp-directory storage backend**. No PostgreSQL, no Redis, no MinIO, no Docker.
It works offline on a clean checkout.

That is only possible because of ADR-0003 (no PostgreSQL-only column types) and
ADR-0027 (UTC normalisation via a type decorator). Both exist to make this work.

The fakes satisfy the same Protocols as the production implementations, so the
code under test is the real code — only the engine is substituted:

```python
class FakeDockerAdapter:
    """Satisfies DockerAdapter with in-memory state and a call log."""
    async def create_container(self, spec): ...
    async def pause_container(self, container_id): ...
    # `self.calls` records every operation, so tests assert on behaviour
```

```python
async def test_full_lifecycle(auth_client, sample_lab, fake_docker):
    await auth_client.post(f"/api/v1/labs/{sample_lab.id}/actions/start", json={})
    await auth_client.post(f"/api/v1/labs/{sample_lab.id}/actions/sleep", json={})

    # Sleep must *pause*, not stop — that distinction is the whole feature.
    assert any(call[0] == "pause_container" for call in fake_docker.calls)
```

### Fixtures

| Fixture | Provides |
| ------- | -------- |
| `engine`, `session_factory`, `session` | Fresh in-memory database per test |
| `admin_user`, `student_user` | Users at different privilege levels |
| `sample_lab` | A draft lab with one service |
| `fake_docker` | Working in-memory Docker |
| `offline_docker` | Null adapter, for degradation tests |
| `temp_storage` | Initialised filesystem backend in `tmp_path` |
| `client` | ASGI client with the DB dependency overridden |
| `auth_client` | The same, authenticated as administrator |

Lifespan is not run for `client` — startup would try to reach Redis and MinIO.
The fixtures install the equivalents directly.

### What the API tests actually assert

Not just "returns 200". The properties that matter:

```python
async def test_reusing_a_refresh_token_revokes_the_whole_family(client, admin_user):
    # rotate A → B, then replay A
    replay = await client.post("/api/v1/auth/refresh", json={"refresh_token": original})
    assert replay.status_code == 401

    # ...and B is dead too — the theft is contained, not just refused
    after = await client.post("/api/v1/auth/refresh", json={"refresh_token": replacement})
    assert after.status_code == 401
```

```python
async def test_unknown_user_is_indistinguishable_from_a_wrong_password(client, admin_user):
    # identical code AND detail, so login is not an enumeration oracle
    assert unknown.json()["code"] == wrong.json()["code"]
    assert unknown.json()["detail"] == wrong.json()["detail"]
```

```python
async def test_student_cannot_see_another_users_private_lab(client, student_user, sample_lab):
    # 404, not 403 — confirming it exists would itself be a leak
    assert response.status_code == 404
```

```python
async def test_snapshot_declares_its_scope_honestly(auth_client, sample_lab):
    manifest = response.json()["manifest"]
    assert manifest["captures_volume_data"] is False
```

```python
async def test_start_without_docker_returns_503(auth_client, sample_lab, offline_docker):
    assert response.status_code == 503
    assert response.json()["code"] == "docker_unavailable"
    # and the lab definition is untouched
    assert (await auth_client.get(...)).json()["status"] == "draft"
```

---

## Frontend

```
src/lib/utils.test.ts            formatting helpers          18 tests
src/lib/api-client.test.ts       transport, auth, errors     16 tests
src/components/ui/ui.test.tsx    component behaviour + a11y  20 tests
```

The API-client tests cover the parts that are easy to get subtly wrong:

- Refresh-on-401 fires **once** and replays the original request.
- Auth endpoints are excluded from retry, so a bad password cannot loop.
- CSRF is echoed on unsafe methods only.
- `FormData` uploads must **not** set `Content-Type` — the browser has to add the
  multipart boundary.
- A network failure is distinguishable from an HTTP error (`status: 0`).

Component tests assert accessibility as behaviour, not decoration:

```tsx
it('is disabled and marked busy while loading', () => {
  // the spinner alone conveys nothing to a screen reader
  expect(button).toHaveAttribute('aria-busy', 'true');
});

it('exposes errors to assistive technology', () => {
  expect(input).toHaveAttribute('aria-invalid', 'true');
  expect(screen.getByRole('alert')).toHaveTextContent('Name is required');
});
```

---

## Writing tests

```python
class TestFeature:
    async def test_states_the_expected_behaviour(self, auth_client, sample_lab):
        """Docstring only when the *why* is not obvious from the name."""
        response = await auth_client.post(...)
        assert response.status_code == 200
```

Name the behaviour, not the mechanism: `test_reusing_a_refresh_token_revokes_the_whole_family`,
not `test_refresh_2`.

Assert the specific thing. `assert response.status_code == 409` and
`assert body["code"] == "invalid_state_transition"` — not `assert response.ok is False`.

Add a comment when a test encodes a *decision*:

```python
# 404, not 403 — revealing that a private lab exists is itself a leak.
assert response.status_code == 404
```

---

## Bugs this suite caught

Recorded because they justify the effort, and because each one would have shipped:

| Bug | Consequence | Fix |
| --- | ----------- | --- |
| Security writes rolled back by their own exception | Brute-force lockout never engaged; token theft detected but **not contained** | ADR-0030 |
| `.env` list parsing | `cp .env.example .env` could not boot — `SettingsError` at import | ADR-0031 |
| Memory reserve computed from *total* | 16 GB host with 2 GB free reported **zero** headroom and refused every lab start | ADR-0029 |
| `.local` email addresses rejected | The **documented default admin address** was invalid | ADR-0028 |
| SQLite naive datetimes | `TypeError` deep inside lifecycle code | ADR-0027 |
| `lines += ...` in a closure | `UnboundLocalError` — **all three report renderers were broken** | Fixed |
| Async lazy-load on tag assignment | `MissingGreenlet` on every lab create | Fixed |
| Datetime in a JSONB bind | Snapshot creation failed with an opaque `StatementError` | Engine-level serialiser |
| Sort validation after the count query | Invalid `?sort=` silently accepted when the result set was empty | Validate before querying |
| Image regex rejected `registry:5000/app:tag` | Private registries unusable | Rewritten with named parts |

---

## CI

```yaml
- run: pip install -e "apps/backend[dev]" -e sdk/python
- run: ruff check apps/backend
- run: mypy apps/backend/app
- run: pytest --cov=app --cov-report=xml
  working-directory: apps/backend

- run: npm ci
- run: npm run typecheck --workspaces --if-present
- run: npm run test --workspace @cyberforge/frontend
- run: npm run build

- run: docker compose config --quiet
```

Worth adding once a PostgreSQL service is available in CI:

```yaml
- run: alembic upgrade head && alembic check   # fails on model/migration drift
```

Drift is otherwise only discovered at deploy time.

---

## Smoke test against a real PostgreSQL

The pytest suite is hermetic by design (ADR-0003) — in-memory SQLite, no
external services — which is what makes it fast and offline. The cost is that
it cannot exercise anything that only exists on PostgreSQL, most importantly the
job queue's `SELECT ... FOR UPDATE SKIP LOCKED` claim, which SQLite cannot
execute at all.

`scripts/smoke.py` covers that gap: 33 checks across health, MFA enrolment and
login enforcement, the engagement/finding/evidence flow, teams, quotas, custom
roles, webhooks, the real queue claim path, audit-chain verification and OpenAPI
generation.

```bash
docker run -d --name cyberforge-smoke -p 55432:5432   -e POSTGRES_USER=cyberforge -e POSTGRES_PASSWORD=cyberforge   -e POSTGRES_DB=cyberforge postgres:16-alpine

cd apps/backend
CYBERFORGE_DATABASE_URL=postgresql+asyncpg://cyberforge:cyberforge@localhost:55432/cyberforge CYBERFORGE_SECRET_KEY=scratch-key-long-enough-0123456789abcdef   alembic upgrade head

python ../../scripts/smoke.py
```

It is worth running. It found a bug 508 hermetic tests missed: the finding
schema defaulted `severity` to `"medium"`, making it indistinguishable from an
explicit choice, so every CVSS-scored finding came out medium regardless of its
vector. Every hermetic test passed `severity` explicitly, so none of them could
see it.

Re-run it on a clean database — it creates named resources and will conflict
with itself otherwise:

```bash
alembic downgrade base && alembic upgrade head
```
