<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Nithees Narendra S -->
# CyberForge and Pragmo

Pragmo (a desktop app for learning to code, for Windows and macOS) gets a Cybersecurity section in version 2.0.
Its courses come from CyberDocs; its optional Docker labs come from this repository's lab catalog. This file
records what was changed here for that, why, and what must stay stable. It's updated with every change made for
the integration.

## The arrangement (decided 13 December 2026)

- **Pragmo does not run the CyberForge platform.** Five containers, PostgreSQL and a web app are too heavy for a
  learner's PC.
- **Pragmo has its own light lab runner.** It calls `docker` with this repository's **lab specs** (data, not
  code):
  - it starts, resets, stops and verifies a lab;
  - it opens a terminal into the lab;
  - it uses only internal networks and publishes nothing on the LAN.
- **This repository is the home of the lab catalog,** used by CyberForge itself, by CyberDocs and by Pragmo.
- **Labs are optional in Pragmo.** Learners without Docker still complete every course.

## What was found when the integration started

- **The public commit could not start (fixed, branch `fix/public-clone`).** The `.gitignore` rule `storage/` also
  hid `apps/backend/app/services/storage/`, which `main.py`, `api/deps.py`, the terminals endpoint, the CLI, the
  middleware and the test fixtures import. A fresh clone was missing `app.services.storage.service`.
- **Kali can't install its tools.** The catalog briefs say `apt install`, but `labnet` is internal, with no
  internet.
- **The catalog's success checks only confirm a target is up,** not that the learner did the task.
- **The terminal can't be turned on through Compose.** `docker-compose.yml` doesn't pass
  `CYBERFORGE_TERMINAL_ENABLED` or `CYBERFORGE_EXPOSURE_ENABLED` to the backend.
- **Services listen on every network interface.** Postgres, Redis (no password), MinIO and the API publish on
  0.0.0.0, not 127.0.0.1.
- **Catalog images use `:latest`,** and several targets are probably Intel-only (slow on Apple Silicon).
- **CyberDocs' generated lab JSON uses `networks`, but the schema expects `networks_spec`** and forbids extra
  keys, so it would be refused.
- **`docs/ROADMAP.md` is out of date,** and links to a working note that isn't in the repository.

## Changes made

| Branch | Change | Why |
| --- | --- | --- |
| `fix/public-clone` | `.gitignore`: runtime rules anchored (`/data/`, `/storage/`, `apps/backend/data/`, `apps/backend/storage/`); `apps/backend/app/services/storage/` added | A fresh clone was missing a package the backend imports. Checked: 747 internal imports resolve in a fresh clone of the branch; `main` was missing `app.services.storage.service` |
| `pragmo-integration` | `AGENTS.md` and this file | Rules for agents and contributors, and what Pragmo depends on |
| `pragmo-integration` | `labs/`: four machines, three lab specs, `labs/tools/build_catalog.py`; `.github/workflows/labs.yml` | Lab machines built for amd64 and arm64, pushed to ghcr.io, smoke-tested with Pragmo's isolation, published as a catalog pinned by digest |
| `pragmo-integration` | `docker-compose.yml`, `.env.example`: published ports on `${BIND_ADDRESS:-127.0.0.1}`; `CYBERFORGE_TERMINAL_ENABLED` and `CYBERFORGE_EXPOSURE_ENABLED` passed through | The stack no longer listens on every interface; the terminal can be turned on through Compose |
| `pragmo-integration` | `labs/machines/player-kali` | The attacker box carries its tools; labs are offline |
| `pragmo-integration` | `docs/ROADMAP.md` | Brought up to date; the link to a working note that isn't in the repository is gone |

## Must stay stable

- The lab spec schema, and published catalog slugs.
- Pinned image digests in catalog specs.
- Release tags `vX.Y.Z`.

## Still to do here (for Pragmo's labs)

- Real success checks per objective, and flags placed per learner (the Challenge model already supports this).
- Add CI that runs `docker compose up`.
- The platform's own catalog (`apps/backend`) still names images by tag; move it to the pinned `labs/` catalog.
