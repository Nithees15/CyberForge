# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""End-to-end smoke test against a real PostgreSQL.

The pytest suite is hermetic by design (ADR-0003): in-memory SQLite, no external
services. That keeps it fast and offline, but it cannot exercise the paths that
only exist on PostgreSQL — most importantly the job queue's
`SELECT ... FOR UPDATE SKIP LOCKED` claim, which SQLite cannot execute at all.

This script fills that gap. It found a real bug the hermetic suite missed: the
finding schema defaulted `severity` to "medium", which made it indistinguishable
from an explicit choice, so every CVSS-scored finding came out medium regardless
of its vector.

    docker run -d --name cyberforge-smoke -p 55432:5432 \
      -e POSTGRES_USER=cyberforge \
      -e POSTGRES_PASSWORD=cyberforge \
      -e POSTGRES_DB=cyberforge \
      postgres:16-alpine

    cd apps/backend && alembic upgrade head
    python ../../scripts/smoke.py

Exit code 0 means every check passed.
"""

# Imports here are deliberately not top-level: the environment must be set
# before anything reads settings. The credentials below are scratch values
# for a throwaway database, not secrets.
# ruff: noqa: PLC0415, S105

import asyncio
import os
import sys

os.environ["CYBERFORGE_DATABASE_URL"] = (
    "postgresql+asyncpg://cyberforge:cyberforge@localhost:55432/cyberforge"
)
os.environ["CYBERFORGE_SECRET_KEY"] = "smoke-secret-key-long-enough-0123456789abcdef"
os.environ["CYBERFORGE_ENV"] = "development"
os.environ["CYBERFORGE_DOCKER_ENABLED"] = "false"
os.environ["CYBERFORGE_REDIS_OPTIONAL"] = "true"
os.environ["CYBERFORGE_STORAGE_BACKEND"] = "filesystem"
os.environ["CYBERFORGE_CSRF_ENABLED"] = "false"
os.environ["CYBERFORGE_RATE_LIMIT_ENABLED"] = "false"
os.environ["CYBERFORGE_LOG_LEVEL"] = "ERROR"
os.environ["CYBERFORGE_BOOTSTRAP_ENABLED"] = "true"
os.environ["CYBERFORGE_BOOTSTRAP_ADMIN_PASSWORD"] = "SmokeTestPassw0rd!23"

import pyotp
from httpx import ASGITransport, AsyncClient

PASSED: list[str] = []
FAILED: list[str] = []

INJECTION_PAYLOAD = "GET /api/search?q=" + chr(39) + " OR 1=1-- HTTP/1.1"


def check(name: str, condition: bool, detail: str = "") -> None:
    (PASSED if condition else FAILED).append(name)
    suffix = f" - {detail}" if detail else ""
    print(f"  {'PASS' if condition else 'FAIL'}  {name}{suffix}")


async def main() -> int:
    from app.db.seed import bootstrap
    from app.db.session import session_scope
    from app.main import create_app

    async with session_scope() as session:
        await bootstrap(session)

    app = create_app()
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://smoke", timeout=30.0
    ) as client:
        client.headers["X-Client-Type"] = "api"

        print("\n-- health --")
        health = await client.get("/health/ready")
        body = health.json()
        # "degraded" is the correct answer here: Redis, MinIO and Docker are all
        # absent in this run, and each is documented to degrade rather than fail.
        check("readiness", health.status_code == 200, body["status"])
        check(
            "postgresql healthy",
            any(c["name"] == "PostgreSQL" and c["status"] == "up" for c in body["components"]),
            ", ".join(f"{c['name']}={c['status']}" for c in body["components"]),
        )

        print("\n-- auth --")
        login = await client.post(
            "/api/v1/auth/login",
            json={"identifier": "admin", "password": "SmokeTestPassw0rd!23"},
        )
        check("login", login.status_code == 200, login.text[:120])
        if login.status_code != 200:
            return 1
        client.headers["Authorization"] = f"Bearer {login.json()['access_token']}"

        print("\n-- MFA --")
        enrol = await client.post("/api/v1/auth/mfa/enrol", json={})
        check("enrol", enrol.status_code == 201, enrol.text[:120])
        secret = enrol.json()["secret"]
        recovery = enrol.json()["recovery_codes"]

        confirm = await client.post(
            "/api/v1/auth/mfa/confirm", json={"code": pyotp.TOTP(secret).now()}
        )
        check("confirm", confirm.status_code == 200 and confirm.json()["enabled"])

        no_code = await client.post(
            "/api/v1/auth/login",
            json={"identifier": "admin", "password": "SmokeTestPassw0rd!23"},
        )
        check(
            "login now demands a second factor",
            no_code.status_code == 401 and no_code.json()["code"] == "mfa_required",
        )

        with_code = await client.post(
            "/api/v1/auth/login",
            json={
                "identifier": "admin",
                "password": "SmokeTestPassw0rd!23",
                "mfa_code": recovery[0],
            },
        )
        check("recovery code completes login", with_code.status_code == 200)

        # Removed again so the rest of the run is not gated on TOTP timing.
        disabled = await client.post(
            "/api/v1/auth/mfa/disable", json={"code": pyotp.TOTP(secret).now()}
        )
        check("disable", disabled.status_code == 200, disabled.text[:120])

        print("\n-- engagements --")
        engagement = await client.post(
            "/api/v1/engagements",
            json={
                "name": "Smoke Assessment",
                "client_name": "Example Ltd",
                "scope_in": ["https://app.example"],
                "scope_out": ["https://legacy.example"],
            },
        )
        check("open engagement", engagement.status_code == 201, engagement.text[:160])
        engagement_id = engagement.json()["id"]

        target = await client.post(
            f"/api/v1/engagements/{engagement_id}/targets",
            json={"identifier": "10.0.0.5", "criticality": "high"},
        )
        check("add target", target.status_code == 201, target.text[:160])

        finding = await client.post(
            f"/api/v1/engagements/{engagement_id}/findings",
            json={
                "title": "Unauthenticated SQL injection in /api/search",
                "cvss_vector": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H",
                "reproduction": INJECTION_PAYLOAD,
                "target_id": target.json()["id"],
            },
        )
        check("record finding", finding.status_code == 201, finding.text[:160])
        found = finding.json()
        check("reference is sequential", found["reference"] == "F-001")
        check(
            "CVSS scored locally",
            abs((found["cvss_score"] or 0) - 9.8) < 0.05,
            str(found["cvss_score"]),
        )
        check("severity derived from the vector", found["severity"] == "critical")

        evidence = await client.post(
            f"/api/v1/findings/{found['id']}/evidence",
            json={"kind": "request_response", "content": INJECTION_PAYLOAD},
        )
        check("attach evidence", evidence.status_code == 201, evidence.text[:160])

        blocked = await client.post(
            f"/api/v1/engagements/{engagement_id}/status", json={"status": "complete"}
        )
        check(
            "cannot complete with open findings",
            blocked.status_code == 409,
            blocked.json().get("detail", "")[:70],
        )

        await client.post(f"/api/v1/findings/{found['id']}/status", json={"status": "remediated"})
        retest = await client.post(
            f"/api/v1/findings/{found['id']}/retest", json={"passed": False}
        )
        check("failed retest reopens the finding", retest.json()["status"] == "open")

        stats = await client.get(f"/api/v1/engagements/{engagement_id}/statistics")
        check(
            "statistics weight severity",
            stats.json()["risk_score"] == 10 and stats.json()["highest_severity"] == "critical",
            str(stats.json()["risk_score"]),
        )

        print("\n-- teams, quotas, roles --")
        team = await client.post("/api/v1/teams", json={"name": "Smoke Team", "max_labs": 5})
        check("create team", team.status_code == 201, team.text[:160])

        quota = await client.get("/api/v1/quotas/me")
        check("quota resolves", quota.status_code == 200, quota.json()["source"]["max_labs"])

        role = await client.post(
            "/api/v1/roles/custom", json={"name": "Smoke Role", "permissions": ["lab:create"]}
        )
        check("create custom role", role.status_code == 201, role.text[:160])

        typo = await client.post(
            "/api/v1/roles/custom", json={"name": "Typo", "permissions": ["lab:crate"]}
        )
        check("typo permission rejected at write time", typo.status_code == 409)

        print("\n-- webhooks --")
        hook = await client.post(
            "/api/v1/webhooks", json={"name": "Smoke", "url": "https://receiver.invalid/hook"}
        )
        check("create webhook", hook.status_code == 201 and bool(hook.json().get("secret")))
        listed = await client.get("/api/v1/webhooks")
        check("secret never returned again", "secret" not in listed.json()[0])

        print("\n-- job queue (PostgreSQL claim path) --")
        import app.services.job_handlers
        from app.services.jobs import JobWorker, enqueue, queue_stats

        async with session_scope() as session:
            job = await enqueue(session, "maintenance.retention", {}, dedupe_key="smoke")
            duplicate = await enqueue(session, "maintenance.retention", {}, dedupe_key="smoke")
        check("enqueue", job is not None)
        check("dedupe collapses duplicates", duplicate is None)

        # The point of running this against PostgreSQL: the claim query uses
        # FOR UPDATE SKIP LOCKED, which SQLite cannot execute.
        processed = await JobWorker().run_once()
        check("worker claimed and ran the job", processed >= 1, f"processed={processed}")

        async with session_scope() as session:
            after = await queue_stats(session)
        check("job succeeded", after["succeeded"] >= 1, str(after))

        queue_api = await client.get("/api/v1/jobs/stats")
        check("queue stats endpoint", queue_api.status_code == 200)
        check(
            "handlers registered",
            "maintenance.retention" in queue_api.json()["registered_kinds"],
        )

        print("\n-- audit integrity --")
        chain = await client.get("/api/v1/audit/verify")
        check("chain verifies", chain.json()["valid"] is True, chain.json()["detail"][:60])
        check("chain covers this run", chain.json()["checked"] > 5, str(chain.json()["checked"]))

        print("\n-- OpenAPI --")
        schema = await client.get("/api/v1/openapi.json")
        check(
            "schema generates",
            schema.status_code == 200,
            f"{len(schema.json()['paths'])} paths",
        )

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for name in FAILED:
        print(f"  FAILED: {name}")
    return 1 if FAILED else 0


sys.exit(asyncio.run(main()))
