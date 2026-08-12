# Coding standards

Conventions with their reasons. A rule without a reason is cargo cult; if the
reason stops applying, change the rule.

---

## Comments

**Explain why, never what.** The code already says what it does.

```python
# Bad — restates the code
# Increment the counter
user.failed_login_count += 1

# Good — explains a decision the reader cannot infer
# Committed before the 401 is raised: the request-scoped session rolls back on
# any exception, which would otherwise discard the counter entirely and mean
# brute-force lockout never engages.
await self._persist_and_raise(InvalidCredentialsError())
```

Comment when:

- a non-obvious decision was made, especially one with a trade-off,
- a workaround exists for an external constraint,
- something looks wrong but is deliberate,
- an invariant must hold for correctness.

Do not comment when the code is self-evident. A comment that restates its line is
worse than none: it is noise, and it rots.

---

## Python

### Typing

`mypy --strict`. Every function annotated, including returns.

```python
async def get_lab(lab_id: uuid.UUID, *, include_deleted: bool = False) -> Lab | None: ...
```

Modern syntax throughout: `X | None`, `list[str]`, `dict[str, Any]`.

**Protocols over ABCs** for adapters. Structural typing means a test fake needs
no inheritance, only the right shape.

### Naming

| Kind | Convention |
| ---- | ---------- |
| Modules, functions, variables | `snake_case` |
| Classes | `PascalCase` |
| Constants | `UPPER_SNAKE_CASE` |
| Private | `_leading_underscore` |
| Booleans | `is_`/`has_`/`can_`/`should_` prefix |
| Async that performs I/O | verb-first: `fetch_`, `load_`, `persist_` |

Names state intent: `ensure_can_modify`, not `check`. `holds_resources`, not
`is_active2`.

### Errors

Raise a typed error from the hierarchy. Never return `None` to mean "failed".

```python
raise NotFoundError("Lab", lab_id)                    # → 404
raise InvalidStateTransitionError(                    # → 409 with recovery info
    current=status.value, action=action.value,
    allowed=[a.value for a in allowed_actions(status)],
)
```

Every error carries a stable `code`. Clients branch on `code`, never on `detail`.

Catch narrowly. A bare `except Exception` needs a comment explaining why swallowing
is correct:

```python
except Exception as exc:  # noqa: BLE001 — a metrics scrape must never 500
    logger.warning("metrics_scrape_hook_failed", error=str(exc))
```

### Async

Never block the event loop. Blocking libraries go to a thread:

```python
# docker-py is synchronous; a direct call would stall every other request
return await asyncio.to_thread(client.containers.list, all=all_containers)
```

Never lazy-load a relationship in async context — it raises `MissingGreenlet`.
Eager-load explicitly:

```python
statement = select(RefreshToken).options(selectinload(RefreshToken.user))
```

### Imports

Standard library, third party, first party — enforced by ruff's isort rules.

Import lazily when a dependency is heavy and optional:

```python
def _build_client(self) -> Any:
    import docker  # noqa: PLC0415 — lazy: an install that never uses Docker
                   # should not pay its import cost or memory
    return docker.DockerClient(...)
```

That is a deliberate exception to "imports at the top", and it is what keeps idle
RSS near 120 MB.

### Logging

Structured, never f-strings:

```python
logger.info("lab_started", lab_id=str(lab.id), services=len(lab.services))
```

Event names are `snake_case` past-tense facts. Request id and user id are bound
automatically by middleware.

---

## TypeScript

### Configuration

`strict`, plus `noUncheckedIndexedAccess`, `noUnusedLocals`,
`noUnusedParameters`, `noImplicitOverride`.

`noUncheckedIndexedAccess` is the one that earns its keep: `array[0]` is
`T | undefined`, which forces you to handle the empty case that would otherwise
be a runtime crash.

No `any`. Use `unknown` and narrow.

### Components

Function components with typed props. Named exports for components, default
exports only for lazy-loaded pages.

```tsx
export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: 'primary' | 'secondary' | 'ghost' | 'danger';
  loading?: boolean;
}
```

Keep the prop surface small. Prefer composition (`<CardHeader>`, `<CardBody>`)
over a growing pile of booleans.

### Data fetching

Server state through TanStack Query, one hook per operation, keys from
`queryKeys`:

```ts
export function useLab(labId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.labs.detail(labId ?? ''),
    queryFn: () => api.get<Lab>(`/labs/${labId}`),
    enabled: Boolean(labId),
  });
}
```

Mutations invalidate through the key hierarchy, never by hand-written key arrays.

### Styling

Semantic tokens only:

```tsx
<div className="bg-surface border-subtle text-muted" />   // good
<div className="bg-slate-900 border-slate-700" />          // bad — unthemeable
```

`cn()` for conditionals — it resolves Tailwind conflicts last-wins, which is what
makes a `className` prop override actually work.

### Accessibility

Not optional.

- Every interactive element is reachable and operable by keyboard.
- Icon-only buttons carry `aria-label`.
- Loading buttons set `aria-busy` — a spinner conveys nothing to a screen reader.
- Errors use `role="alert"` and are linked via `aria-describedby`.
- Modals set `aria-modal`, are labelled, trap Escape, and restore focus on close.
- Progress indicators use `role="meter"` with real values.
- Colour is never the sole signal — pair it with text or an icon.

Component tests assert these as behaviour.

---

## API design

### Endpoints are thin

```python
@router.post("/labs", response_model=LabResponse, status_code=201)
async def create_lab(
    payload: LabCreate,
    labs: LabServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[User, Depends(require(Permission.LAB_CREATE))],
) -> LabResponse:
    lab = await labs.create(payload, owner=user, request=request_ctx)
    return LabResponse.model_validate(await labs.to_detail_dict(lab, user=user))
```

Validate, call a service, serialise. Any business rule in an endpoint is in the
wrong place.

### Inputs are strict

`*Create`/`*Update` extend `StrictSchemaBase` (`extra="forbid"`), so a client
typo is a 422 rather than a silently ignored field.

### Document the non-obvious

OpenAPI descriptions should explain trade-offs and limits, not restate the path:

```python
@router.post(
    "/labs/{lab_id}/snapshots",
    description=(
        "Captures the lab **definition** plus runtime metadata.\n\n"
        "**Scope:** v1 does not capture container filesystems or volume "
        "contents. The manifest records `captures_volume_data: false` so "
        "restores never over-promise."
    ),
)
```

---

## Testing

Test behaviour, not implementation. Name the behaviour:

```python
def test_reusing_a_refresh_token_revokes_the_whole_family(...)   # good
def test_refresh_2(...)                                          # bad
```

Assert specifically — a status code *and* the error `code`, not `response.ok`.

Comment a test when it encodes a decision:

```python
# 404, not 403 — revealing that a private lab exists is itself a leak.
assert response.status_code == 404
```

---

## Honesty

The rule that outranks the rest: **the API and the UI must not imply more than
the implementation delivers.**

```python
"captures_volume_data": False       # not omitted, not implied true
```

```python
return plugin, had_routes           # → restart_required, because routes on a
                                    #   running ASGI app genuinely cannot be
                                    #   unmounted
```

```python
enforcement = "advisory"            # this rule is recorded, not packet-filtered
```

When something is scaffolded rather than finished, say so — in the response, the
docs and the UI. A `501 not_implemented` with a clear message is better than a
plausible-looking endpoint that quietly does nothing.

---

## Tooling

```bash
ruff check apps/backend          # lint (E, W, F, I, B, C4, UP, S, ASYNC, RUF)
ruff format apps/backend
mypy apps/backend/app            # strict

npm run typecheck --workspaces
npm run lint --workspace @cyberforge/frontend
npm run format
```

Line length 100. Ruff's `S` (bandit) rules are on — a `# noqa: S...` needs a
comment saying why it is safe.

---

## Commits

```
<type>(<scope>): <subject>

feat(labs): add auto-sleep for idle labs
fix(auth): commit failed-login counter before raising
docs(security): document the Docker socket risk
```

Types: `feat`, `fix`, `docs`, `refactor`, `test`, `chore`, `perf`.

The body explains *why*. The diff already shows what.
