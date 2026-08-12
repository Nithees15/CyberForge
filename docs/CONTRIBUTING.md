# Contributing

## Setup

See [DEVELOPMENT.md](DEVELOPMENT.md). The short version:

```bash
cp .env.example .env
python -m venv .venv && source .venv/bin/activate
pip install -e "apps/backend[dev]" -e sdk/python
npm install
docker compose up -d postgres redis minio
cd apps/backend && alembic upgrade head
```

---

## Workflow

1. **Open an issue first** for anything non-trivial. Describe the problem before
   the solution — it is much cheaper to disagree about a problem statement than
   about a finished branch.
2. Branch: `feat/short-description`, `fix/short-description`, `docs/...`.
3. Make the change, with tests.
4. Run the checks below.
5. Open a PR explaining *why*, not what.

### Before pushing

```bash
# Backend
cd apps/backend
ruff check . && ruff format --check .
mypy app
pytest

# Frontend
npm run typecheck --workspace @cyberforge/frontend
npm run lint --workspace @cyberforge/frontend
npm run test --workspace @cyberforge/frontend
npm run build

# Infrastructure
docker compose config --quiet
```

If you touched a model:

```bash
cd apps/backend
alembic upgrade head && alembic check     # must report no drift
```

---

## What a good PR looks like

**One concern.** A bug fix and a refactor in the same PR are two PRs.

**Tests that would fail without the change.** A test that passes before and
after is documentation, not verification.

**A description that answers "why".** The diff shows what changed. What it cannot
show is what alternative you rejected and why.

**Decisions recorded.** If you resolved an ambiguity — a trade-off, a
non-obvious default, a deliberate limitation — add an ADR to
[DECISIONS.md](DECISIONS.md). That file is the reason this codebase can be
picked up months later.

**Honest scope.** If you shipped 80% of something, say so in the API response and
the UI, not only in the PR description. A `501 not_implemented` with a clear
message beats an endpoint that looks finished and is not.

---

## Code review

Reviewers look for, roughly in order:

1. **Correctness** — does it do what it claims, including the failure paths?
2. **Honesty** — do the API, the UI and the docs match what the code delivers?
3. **Layering** — no business logic in endpoints, no SQL in services, nothing in
   `core/` importing upward.
4. **Security** — permission checked, ownership checked, input validated,
   mutation audited.
5. **Tests** — do they assert behaviour, and would they catch the regression?
6. **Comments** — do they explain *why*? A comment restating the code should be
   deleted.

Not looked for: style. `ruff` and `prettier` settle that, and neither reviewer
nor author should spend attention on it.

---

## Things that will be pushed back on

| Pattern | Why |
| ------- | --- |
| Business logic in an endpoint | Untestable without HTTP; duplicated by the next caller |
| Raw SQL or query building in a service | Bypasses soft-delete scoping and the sort allow-list |
| `except Exception:` with no comment | Hides real failures |
| A new dependency without justification | Every one costs install size, idle memory and upgrade surface |
| Blocking I/O in an async function | Stalls the event loop for every other request |
| `any` in TypeScript | Defeats the point of the strict config |
| A comment restating its line | Noise that rots |
| An API that implies more than it does | The rule this project cares about most |
| A missing permission check | Enforce in `deps`, not in the handler body |
| A test that only asserts `status_code == 200` | Does not verify the thing that matters |

---

## Adding a dependency

Justify it in the PR:

- What problem does it solve that the standard library or an existing dependency
  does not?
- What does it cost — install size, import time, transitive tree?
- Is it maintained?
- What happens if it is abandoned?

The bar is deliberately high. The backend has 14 direct runtime dependencies and
the frontend UI kit has none beyond React, Tailwind, lucide and clsx/tw-merge —
that is why idle RSS is ~120 MB and the SPA is ~150 KB gzipped.

---

## Documentation

Update docs in the same PR as the change. Specifically:

| Change | Also update |
| ------ | ----------- |
| An endpoint | [API.md](API.md) and the OpenAPI description |
| A model | [DATABASE.md](DATABASE.md) + a migration |
| A decision or trade-off | [DECISIONS.md](DECISIONS.md) |
| A security-relevant behaviour | [SECURITY.md](SECURITY.md) |
| A new directory | [STRUCTURE.md](STRUCTURE.md) |
| Anything a deployer must know | [DEPLOYMENT.md](DEPLOYMENT.md) |

Documentation that lies is worse than documentation that is missing.

---

## Reporting bugs

Include:

- What you expected, what happened, and how to reproduce it.
- Version (`GET /api/v1/system/info`).
- The `request_id` from the error response — it correlates directly with a
  logged traceback.
- Relevant `docker compose logs backend` output.

For security vulnerabilities, use a private advisory rather than a public issue —
see [SECURITY.md](SECURITY.md).

---

## Licence

CyberForge is licensed under the **GNU General Public License v3.0** (`GPL-3.0-only`);
the full text is in [LICENSE](../LICENSE). By contributing you agree that your
contributions are licensed under the same terms.

Every source file carries an SPDX header:

```
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
```

Keep it on any new file you add.
