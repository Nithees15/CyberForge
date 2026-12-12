<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Nithees Narendra S -->
# Rules for AI agents and contributors

Read this before changing anything. The details are in `docs/CODING_STANDARDS.md` and `docs/CONTRIBUTING.md`;
this file sums them up and adds what Pragmo depends on.

## Rules from this repository

- **Comments explain why, never what.** Python passes `mypy --strict`, with every function annotated. Imports are
  lazy where the standards say so.
- **Run the gates before pushing:** `scripts/verify.sh` (or `scripts/verify.ps1`), i.e. ruff, mypy, pytest,
  frontend typecheck, tests and build.
- **Every new dependency is justified:** the problem it solves, its cost, its maintenance, and the fallback if it
  is abandoned.
- **Every source file carries the SPDX header:** `SPDX-License-Identifier: GPL-3.0-only` and the copyright line.
- **Decisions get an ADR** in `docs/DECISIONS.md`.
- **Security defaults stay safe.** Lab networks are internal by default; exec, terminal, exposure and image
  building are off by default. Never weaken a default to make something easier.

## What Pragmo depends on (don't break these without updating Pragmo)

See `docs/PRAGMO-INTEGRATION.md`. In short:

- **The lab spec format** (`apps/backend/app/schemas/lab.py`) and the **catalog slugs** (`web/dvwa`,
  `player/kali`, …). Pragmo's lab runner reads specs from this repository's releases and refers to labs by
  slug. A published slug never changes meaning; retire it and add a new one instead.
- **Catalog specs pin image digests,** so a lab is the same for every learner and is downloaded once.
- **Success checks test the objective, not just that the target is up,** and flags are placed per learner.
- **Releases are tagged `vX.Y.Z`;** Pragmo pins the release it uses.

## How work is done

- Work on a branch; the owner decides what is pushed and when.
- Commit at meaningful checkpoints, with a message saying what changed and why. No AI attribution in commits.
