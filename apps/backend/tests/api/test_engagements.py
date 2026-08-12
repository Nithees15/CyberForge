# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Engagement, finding and evidence endpoints — the pen-testing workflow."""

from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.asyncio

CRITICAL_VECTOR = "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"


async def _open_engagement(client: AsyncClient, **overrides: Any) -> dict[str, Any]:
    payload = {
        "name": "Acme Q3 External",
        "client_name": "Acme Corp",
        "kind": "web",
        "methodology": "grey_box",
        "scope_in": ["https://acme.example"],
        "scope_out": ["https://legacy.acme.example"],
        **overrides,
    }
    response = await client.post("/api/v1/engagements", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def _add_finding(client: AsyncClient, engagement_id: str, **overrides: Any) -> dict[str, Any]:
    payload = {"title": "SQL injection in /search", "severity": "high", **overrides}
    response = await client.post(f"/api/v1/engagements/{engagement_id}/findings", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


# --------------------------------------------------------------- engagements


async def test_open_an_engagement(auth_client: AsyncClient) -> None:
    engagement = await _open_engagement(auth_client)

    assert engagement["slug"] == "acme-q3-external"
    assert engagement["status"] == "draft"
    assert engagement["scope_out"] == ["https://legacy.acme.example"]


async def test_duplicate_name_is_a_conflict(auth_client: AsyncClient) -> None:
    await _open_engagement(auth_client)
    response = await auth_client.post("/api/v1/engagements", json={"name": "Acme Q3 External"})

    assert response.status_code == 409
    assert response.json()["code"] == "already_exists"


async def test_end_date_before_start_is_rejected(auth_client: AsyncClient) -> None:
    response = await auth_client.post(
        "/api/v1/engagements",
        json={"name": "Backwards", "starts_on": "2026-08-01", "ends_on": "2026-07-01"},
    )
    assert response.status_code == 422


async def test_status_workflow(auth_client: AsyncClient) -> None:
    engagement = await _open_engagement(auth_client)

    for target in ("scoping", "active", "reporting", "complete"):
        response = await auth_client.post(
            f"/api/v1/engagements/{engagement['id']}/status", json={"status": target}
        )
        assert response.status_code == 200, response.text
        assert response.json()["status"] == target


async def test_cannot_complete_with_open_findings(auth_client: AsyncClient) -> None:
    """Open findings are either real and belong in the report, or they should
    be explicitly triaged first."""
    engagement = await _open_engagement(auth_client)
    await _add_finding(auth_client, engagement["id"])

    response = await auth_client.post(
        f"/api/v1/engagements/{engagement['id']}/status", json={"status": "complete"}
    )

    assert response.status_code == 409
    assert "still open" in response.json()["detail"]


async def test_completing_is_allowed_once_findings_are_triaged(
    auth_client: AsyncClient,
) -> None:
    engagement = await _open_engagement(auth_client)
    finding = await _add_finding(auth_client, engagement["id"])

    await auth_client.post(
        f"/api/v1/findings/{finding['id']}/status", json={"status": "accepted_risk"}
    )
    response = await auth_client.post(
        f"/api/v1/engagements/{engagement['id']}/status", json={"status": "complete"}
    )

    assert response.status_code == 200


async def test_unknown_status_is_rejected(auth_client: AsyncClient) -> None:
    engagement = await _open_engagement(auth_client)
    response = await auth_client.post(
        f"/api/v1/engagements/{engagement['id']}/status", json={"status": "finished"}
    )
    assert response.status_code == 422


# ------------------------------------------------------------------ targets


async def test_add_and_remove_a_target(auth_client: AsyncClient) -> None:
    engagement = await _open_engagement(auth_client)

    created = await auth_client.post(
        f"/api/v1/engagements/{engagement['id']}/targets",
        json={"identifier": "10.0.0.5", "kind": "host", "criticality": "high"},
    )
    assert created.status_code == 201, created.text
    target = created.json()

    listed = await auth_client.get(f"/api/v1/engagements/{engagement['id']}")
    assert [t["identifier"] for t in listed.json()["targets"]] == ["10.0.0.5"]

    removed = await auth_client.delete(
        f"/api/v1/engagements/{engagement['id']}/targets/{target['id']}"
    )
    assert removed.status_code == 200


async def test_duplicate_target_is_a_conflict(auth_client: AsyncClient) -> None:
    engagement = await _open_engagement(auth_client)
    body = {"identifier": "10.0.0.5"}

    await auth_client.post(f"/api/v1/engagements/{engagement['id']}/targets", json=body)
    response = await auth_client.post(f"/api/v1/engagements/{engagement['id']}/targets", json=body)

    assert response.status_code == 409


# ----------------------------------------------------------------- findings


async def test_references_are_sequential_per_engagement(auth_client: AsyncClient) -> None:
    first = await _open_engagement(auth_client)
    second = await _open_engagement(auth_client, name="Other Engagement")

    assert (await _add_finding(auth_client, first["id"]))["reference"] == "F-001"
    assert (await _add_finding(auth_client, first["id"], title="XSS"))["reference"] == "F-002"
    assert (await _add_finding(auth_client, second["id"]))["reference"] == "F-001"


async def test_cvss_vector_sets_score_and_severity(auth_client: AsyncClient) -> None:
    """Severity is derived from the vector when none is supplied.

    Regression: the schema used to default `severity` to "medium", which made
    it indistinguishable from an explicit choice — so every CVSS-scored finding
    silently came out medium regardless of its vector.
    """
    engagement = await _open_engagement(auth_client)

    response = await auth_client.post(
        f"/api/v1/engagements/{engagement['id']}/findings",
        json={"title": "Derived severity", "cvss_vector": CRITICAL_VECTOR},
    )
    finding = response.json()

    assert finding["cvss_score"] == pytest.approx(9.8, abs=0.05)
    assert finding["severity"] == "critical"


async def test_explicit_severity_is_not_overwritten_by_cvss(auth_client: AsyncClient) -> None:
    """A tester may justifiably rate a finding below its raw CVSS score."""
    engagement = await _open_engagement(auth_client)

    finding = await _add_finding(
        auth_client, engagement["id"], severity="low", cvss_vector=CRITICAL_VECTOR
    )

    assert finding["cvss_score"] == pytest.approx(9.8, abs=0.05)
    assert finding["severity"] == "low"


async def test_severity_defaults_to_medium_without_a_vector(auth_client: AsyncClient) -> None:
    engagement = await _open_engagement(auth_client)

    response = await auth_client.post(
        f"/api/v1/engagements/{engagement['id']}/findings",
        json={"title": "No vector, no severity"},
    )

    assert response.json()["severity"] == "medium"


async def test_statistics_reflect_the_derived_severity(auth_client: AsyncClient) -> None:
    """The bug above surfaced downstream as a wrong headline risk score."""
    engagement = await _open_engagement(auth_client)
    await auth_client.post(
        f"/api/v1/engagements/{engagement['id']}/findings",
        json={"title": "Critical by vector", "cvss_vector": CRITICAL_VECTOR},
    )

    stats = (await auth_client.get(f"/api/v1/engagements/{engagement['id']}/statistics")).json()

    assert stats["highest_severity"] == "critical"
    assert stats["risk_score"] == 10


async def test_invalid_cvss_vector_is_rejected(auth_client: AsyncClient) -> None:
    engagement = await _open_engagement(auth_client)
    response = await auth_client.post(
        f"/api/v1/engagements/{engagement['id']}/findings",
        json={"title": "Bad vector", "cvss_vector": "CVSS:3.1/AV:X"},
    )
    assert response.status_code == 422


async def test_findings_can_be_filtered(auth_client: AsyncClient) -> None:
    engagement = await _open_engagement(auth_client)
    await _add_finding(auth_client, engagement["id"], severity="critical")
    await _add_finding(auth_client, engagement["id"], title="Info leak", severity="info")

    response = await auth_client.get(
        f"/api/v1/engagements/{engagement['id']}/findings", params={"severity": "critical"}
    )

    assert response.status_code == 200
    assert response.json()["meta"]["total"] == 1


async def test_remediation_stamps_a_timestamp(auth_client: AsyncClient) -> None:
    engagement = await _open_engagement(auth_client)
    finding = await _add_finding(auth_client, engagement["id"])

    response = await auth_client.post(
        f"/api/v1/findings/{finding['id']}/status", json={"status": "remediated"}
    )

    assert response.json()["remediated_at"] is not None


async def test_a_failed_retest_reopens_the_finding(auth_client: AsyncClient) -> None:
    """'We fixed it' and 'we confirmed the fix' are different claims."""
    engagement = await _open_engagement(auth_client)
    finding = await _add_finding(auth_client, engagement["id"])
    await auth_client.post(
        f"/api/v1/findings/{finding['id']}/status", json={"status": "remediated"}
    )

    response = await auth_client.post(
        f"/api/v1/findings/{finding['id']}/retest",
        json={"passed": False, "notes": "Still exploitable via the mobile endpoint"},
    )

    body = response.json()
    assert body["status"] == "open"
    assert body["retest_result"] == "failed"


async def test_a_passed_retest_marks_it_remediated(auth_client: AsyncClient) -> None:
    engagement = await _open_engagement(auth_client)
    finding = await _add_finding(auth_client, engagement["id"])

    response = await auth_client.post(
        f"/api/v1/findings/{finding['id']}/retest", json={"passed": True}
    )

    assert response.json()["status"] == "remediated"
    assert response.json()["retest_result"] == "passed"


# ----------------------------------------------------------------- evidence


async def test_inline_evidence_round_trips(auth_client: AsyncClient) -> None:
    engagement = await _open_engagement(auth_client)
    finding = await _add_finding(auth_client, engagement["id"])

    response = await auth_client.post(
        f"/api/v1/findings/{finding['id']}/evidence",
        json={
            "kind": "request_response",
            "caption": "Injected payload and the resulting error",
            "content": "GET /search?q=' OR 1=1-- HTTP/1.1",
            "content_language": "http",
        },
    )

    assert response.status_code == 201, response.text
    assert response.json()["position"] == 0

    detail = await auth_client.get(f"/api/v1/findings/{finding['id']}")
    assert len(detail.json()["evidence"]) == 1


async def test_evidence_positions_increment(auth_client: AsyncClient) -> None:
    engagement = await _open_engagement(auth_client)
    finding = await _add_finding(auth_client, engagement["id"])

    positions = []
    for index in range(3):
        response = await auth_client.post(
            f"/api/v1/findings/{finding['id']}/evidence",
            json={"kind": "note", "content": f"step {index}"},
        )
        positions.append(response.json()["position"])

    assert positions == [0, 1, 2]


async def test_evidence_needs_content_or_an_object(auth_client: AsyncClient) -> None:
    engagement = await _open_engagement(auth_client)
    finding = await _add_finding(auth_client, engagement["id"])

    response = await auth_client.post(
        f"/api/v1/findings/{finding['id']}/evidence", json={"kind": "note"}
    )
    assert response.status_code == 422


# --------------------------------------------------------------- statistics


async def test_statistics_weight_severity(auth_client: AsyncClient) -> None:
    engagement = await _open_engagement(auth_client)
    await _add_finding(auth_client, engagement["id"], severity="critical")
    await _add_finding(auth_client, engagement["id"], title="B", severity="info")
    await _add_finding(auth_client, engagement["id"], title="C", severity="info")

    stats = (await auth_client.get(f"/api/v1/engagements/{engagement['id']}/statistics")).json()

    assert stats["total_findings"] == 3
    assert stats["open_findings"] == 3
    assert stats["highest_severity"] == "critical"
    assert stats["risk_score"] == 10, "informational findings add nothing"


# ------------------------------------------------------------------- CVSS


async def test_cvss_scoring_endpoint(auth_client: AsyncClient) -> None:
    response = await auth_client.post("/api/v1/cvss/score", json={"vector": CRITICAL_VECTOR})

    assert response.status_code == 200
    assert response.json() == {
        "vector": CRITICAL_VECTOR,
        "score": pytest.approx(9.8, abs=0.05),
        "severity": "critical",
    }


async def test_cvss_scoring_rejects_nonsense(auth_client: AsyncClient) -> None:
    response = await auth_client.post("/api/v1/cvss/score", json={"vector": "nonsense"})
    assert response.status_code == 400


# ---------------------------------------------------------------- authorisation


async def test_a_student_cannot_open_an_engagement(client: AsyncClient, student_user: Any) -> None:
    login = await client.post(
        "/api/v1/auth/login",
        json={"identifier": "student", "password": "TestPassw0rd!23"},
        headers={"X-Client-Type": "api"},
    )
    token = login.json()["access_token"]

    response = await client.post(
        "/api/v1/engagements",
        json={"name": "Unauthorised"},
        headers={"Authorization": f"Bearer {token}", "X-Client-Type": "api"},
    )

    assert response.status_code == 403
    assert response.json()["code"] == "permission_denied"


async def test_anonymous_access_is_refused(client: AsyncClient) -> None:
    assert (await client.get("/api/v1/engagements")).status_code == 401
