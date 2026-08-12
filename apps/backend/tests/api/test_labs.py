# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Lab endpoints, over HTTP."""

from __future__ import annotations

import pytest
from httpx import AsyncClient

from app.models import Lab, User

pytestmark = [pytest.mark.api, pytest.mark.asyncio]


class TestLabCrud:
    async def test_create_lab_starts_in_draft(self, auth_client: AsyncClient) -> None:
        response = await auth_client.post(
            "/api/v1/labs",
            json={
                "name": "Test Lab",
                "description": "Created by a test",
                "category": "web",
                "difficulty": "beginner",
                "tags": ["test", "web"],
                "services": [{"name": "web", "image": "nginx:1.27-alpine", "networks": ["labnet"]}],
            },
        )
        assert response.status_code == 201
        body = response.json()
        assert body["status"] == "draft"
        assert body["slug"] == "test-lab"
        assert len(body["services"]) == 1
        assert sorted(body["tags"]) == ["test", "web"]
        # The server publishes the legal actions so the UI never guesses.
        assert set(body["allowed_actions"]) == {"start", "archive"}

    async def test_slug_collisions_are_resolved(self, auth_client: AsyncClient) -> None:
        first = await auth_client.post("/api/v1/labs", json={"name": "Duplicate Name"})
        second = await auth_client.post("/api/v1/labs", json={"name": "Duplicate Name"})
        assert first.json()["slug"] == "duplicate-name"
        assert second.json()["slug"] == "duplicate-name-2"

    async def test_explicit_slug_collision_is_an_error(
        self, auth_client: AsyncClient, sample_lab: Lab
    ) -> None:
        """An explicit slug must not be silently changed underneath the caller."""
        response = await auth_client.post(
            "/api/v1/labs", json={"name": "Another", "slug": "sample-lab"}
        )
        assert response.status_code == 409

    async def test_get_lab_returns_detail(self, auth_client: AsyncClient, sample_lab: Lab) -> None:
        response = await auth_client.get(f"/api/v1/labs/{sample_lab.id}")
        assert response.status_code == 200
        assert response.json()["slug"] == "sample-lab"

    async def test_unknown_lab_returns_404(self, auth_client: AsyncClient) -> None:
        response = await auth_client.get("/api/v1/labs/00000000-0000-0000-0000-000000000000")
        assert response.status_code == 404
        assert response.json()["code"] == "not_found"

    async def test_update_lab(self, auth_client: AsyncClient, sample_lab: Lab) -> None:
        response = await auth_client.patch(
            f"/api/v1/labs/{sample_lab.id}",
            json={"name": "Renamed Lab", "difficulty": "advanced"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["name"] == "Renamed Lab"
        assert body["difficulty"] == "advanced"
        assert body["revision"] == 2

    async def test_delete_lab_is_soft_by_default(
        self, auth_client: AsyncClient, sample_lab: Lab
    ) -> None:
        response = await auth_client.delete(f"/api/v1/labs/{sample_lab.id}")
        assert response.status_code == 200
        assert (await auth_client.get(f"/api/v1/labs/{sample_lab.id}")).status_code == 404

        restored = await auth_client.post(f"/api/v1/labs/{sample_lab.id}/restore")
        assert restored.status_code == 200

    async def test_clone_produces_a_private_draft(
        self, auth_client: AsyncClient, sample_lab: Lab
    ) -> None:
        response = await auth_client.post(f"/api/v1/labs/{sample_lab.id}/clone", json={})
        assert response.status_code == 201
        clone = response.json()
        assert clone["id"] != str(sample_lab.id)
        assert clone["status"] == "draft"
        assert clone["visibility"] == "private"
        assert len(clone["services"]) == 1
        # Runtime identifiers must never be copied.
        assert clone["services"][0]["container_id"] is None


class TestValidation:
    async def test_privileged_host_port_is_rejected(self, auth_client: AsyncClient) -> None:
        response = await auth_client.post(
            "/api/v1/labs",
            json={
                "name": "Bad Ports",
                "services": [
                    {"name": "web", "image": "nginx", "ports": [{"container": 80, "host": 80}]}
                ],
            },
        )
        assert response.status_code == 422

    async def test_docker_socket_bind_mount_is_rejected(self, auth_client: AsyncClient) -> None:
        """This would let a lab container control the host's Docker daemon."""
        response = await auth_client.post(
            "/api/v1/labs",
            json={
                "name": "Escape Attempt",
                "services": [
                    {
                        "name": "x",
                        "image": "alpine",
                        "volumes": [
                            {"source": "/var/run/docker.sock", "target": "/sock", "type": "bind"}
                        ],
                    }
                ],
            },
        )
        assert response.status_code == 422

    async def test_unknown_field_is_rejected(self, auth_client: AsyncClient) -> None:
        response = await auth_client.post(
            "/api/v1/labs", json={"name": "Typo Lab", "descriptionn": "misspelled"}
        )
        assert response.status_code == 422


class TestLifecycle:
    async def test_illegal_transition_returns_409_with_guidance(
        self, auth_client: AsyncClient, sample_lab: Lab
    ) -> None:
        response = await auth_client.post(f"/api/v1/labs/{sample_lab.id}/actions/sleep", json={})
        assert response.status_code == 409
        body = response.json()
        assert body["code"] == "invalid_state_transition"
        assert body["current_state"] == "draft"
        assert set(body["allowed_actions"]) == {"start", "archive"}

    async def test_start_provisions_and_runs_the_lab(
        self, auth_client: AsyncClient, sample_lab: Lab, fake_docker
    ) -> None:
        response = await auth_client.post(f"/api/v1/labs/{sample_lab.id}/actions/start", json={})
        assert response.status_code == 200
        body = response.json()
        assert body["lab"]["status"] == "running"
        assert body["result"]["succeeded"] == ["web"]
        assert not body["result"]["failed"]

        # A network and a container were actually created.
        assert any(call[0] == "create_network" for call in fake_docker.calls)
        assert any(call[0] == "create_container" for call in fake_docker.calls)

    async def test_full_lifecycle_start_sleep_resume_stop(
        self, auth_client: AsyncClient, sample_lab: Lab, fake_docker
    ) -> None:
        lab_id = sample_lab.id

        started = await auth_client.post(f"/api/v1/labs/{lab_id}/actions/start", json={})
        assert started.json()["lab"]["status"] == "running"

        # Sleep pauses containers — CPU freed, memory retained (ADR-0011).
        slept = await auth_client.post(f"/api/v1/labs/{lab_id}/actions/sleep", json={})
        assert slept.json()["lab"]["status"] == "sleeping"
        assert any(call[0] == "pause_container" for call in fake_docker.calls)

        resumed = await auth_client.post(f"/api/v1/labs/{lab_id}/actions/resume", json={})
        assert resumed.json()["lab"]["status"] == "running"
        assert any(call[0] == "unpause_container" for call in fake_docker.calls)

        stopped = await auth_client.post(f"/api/v1/labs/{lab_id}/actions/stop", json={})
        assert stopped.json()["lab"]["status"] == "stopped"
        assert any(call[0] == "remove_container" for call in fake_docker.calls)

    async def test_starting_without_services_is_refused(
        self, auth_client: AsyncClient, fake_docker
    ) -> None:
        created = await auth_client.post("/api/v1/labs", json={"name": "Empty Lab"})
        lab_id = created.json()["id"]

        response = await auth_client.post(f"/api/v1/labs/{lab_id}/actions/start", json={})
        assert response.status_code == 409
        assert "no services" in response.json()["detail"].lower()

    async def test_start_without_docker_returns_503(
        self, auth_client: AsyncClient, sample_lab: Lab, offline_docker
    ) -> None:
        """Degradation must be explicit and actionable, not a 500."""
        response = await auth_client.post(f"/api/v1/labs/{sample_lab.id}/actions/start", json={})
        assert response.status_code == 503
        assert response.json()["code"] == "docker_unavailable"

        # The lab definition is untouched.
        lab = await auth_client.get(f"/api/v1/labs/{sample_lab.id}")
        assert lab.json()["status"] == "draft"

    async def test_running_lab_cannot_be_edited(
        self, auth_client: AsyncClient, sample_lab: Lab, fake_docker
    ) -> None:
        await auth_client.post(f"/api/v1/labs/{sample_lab.id}/actions/start", json={})
        response = await auth_client.patch(f"/api/v1/labs/{sample_lab.id}", json={"name": "Nope"})
        assert response.status_code == 409

    async def test_running_lab_cannot_be_deleted(
        self, auth_client: AsyncClient, sample_lab: Lab, fake_docker
    ) -> None:
        await auth_client.post(f"/api/v1/labs/{sample_lab.id}/actions/start", json={})
        response = await auth_client.delete(f"/api/v1/labs/{sample_lab.id}")
        assert response.status_code == 409


class TestSearchAndFiltering:
    async def test_listing_returns_a_paginated_envelope(
        self, auth_client: AsyncClient, sample_lab: Lab
    ) -> None:
        response = await auth_client.get("/api/v1/labs")
        assert response.status_code == 200
        body = response.json()
        assert body["meta"]["total"] == 1
        assert body["meta"]["page"] == 1
        assert len(body["items"]) == 1

    async def test_search_filters_by_term(self, auth_client: AsyncClient, sample_lab: Lab) -> None:
        assert (await auth_client.get("/api/v1/labs?q=sample")).json()["meta"]["total"] == 1
        assert (await auth_client.get("/api/v1/labs?q=zzzz")).json()["meta"]["total"] == 0

    async def test_status_filter(self, auth_client: AsyncClient, sample_lab: Lab) -> None:
        assert (await auth_client.get("/api/v1/labs?status=draft")).json()["meta"]["total"] == 1
        assert (await auth_client.get("/api/v1/labs?status=running")).json()["meta"]["total"] == 0

    async def test_stats_endpoint(self, auth_client: AsyncClient, sample_lab: Lab) -> None:
        response = await auth_client.get("/api/v1/labs/stats")
        assert response.status_code == 200
        assert response.json()["draft"] == 1

    async def test_state_machine_is_published(self, auth_client: AsyncClient) -> None:
        response = await auth_client.get("/api/v1/labs/state-machine")
        assert response.status_code == 200
        body = response.json()
        assert body["transitions"]["draft"]["start"] == "provisioning"
        assert "stopped" in body["editable_statuses"]


class TestImportExport:
    async def test_export_import_round_trip(
        self, auth_client: AsyncClient, sample_lab: Lab
    ) -> None:
        export = await auth_client.get(f"/api/v1/labs/{sample_lab.id}/export")
        assert export.status_code == 200
        document = export.json()
        assert document["checksum"]
        assert len(document["services"]) == 1

        imported = await auth_client.post(
            "/api/v1/labs/import",
            json={
                "format_version": document["format_version"],
                "lab": document["lab"],
                "services": document["services"],
                "tags": document["tags"],
                "new_name": "Reimported Lab",
            },
        )
        assert imported.status_code == 201
        body = imported.json()
        assert body["name"] == "Reimported Lab"
        # An import must never publish a lab to other users.
        assert body["visibility"] == "private"
        assert body["status"] == "draft"
        assert len(body["services"]) == 1

    async def test_unsupported_export_format_is_rejected(self, auth_client: AsyncClient) -> None:
        response = await auth_client.post(
            "/api/v1/labs/import", json={"format_version": "2.0", "lab": {"name": "x"}}
        )
        assert response.status_code == 422


class TestSnapshots:
    async def test_snapshot_declares_its_scope_honestly(
        self, auth_client: AsyncClient, sample_lab: Lab
    ) -> None:
        """The manifest must not imply volume data was captured when it was not."""
        response = await auth_client.post(
            f"/api/v1/labs/{sample_lab.id}/snapshots",
            json={"name": "snap-1", "description": "test snapshot"},
        )
        assert response.status_code == 201
        manifest = response.json()["manifest"]
        assert manifest["captures_definition"] is True
        assert manifest["captures_volume_data"] is False
        assert manifest["captures_container_filesystem"] is False

    async def test_duplicate_snapshot_name_is_rejected(
        self, auth_client: AsyncClient, sample_lab: Lab
    ) -> None:
        await auth_client.post(f"/api/v1/labs/{sample_lab.id}/snapshots", json={"name": "snap"})
        second = await auth_client.post(
            f"/api/v1/labs/{sample_lab.id}/snapshots", json={"name": "snap"}
        )
        assert second.status_code == 409

    async def test_restore_takes_a_safety_snapshot_first(
        self, auth_client: AsyncClient, sample_lab: Lab
    ) -> None:
        created = await auth_client.post(
            f"/api/v1/labs/{sample_lab.id}/snapshots", json={"name": "before-change"}
        )
        snapshot_id = created.json()["id"]

        await auth_client.patch(f"/api/v1/labs/{sample_lab.id}", json={"name": "Changed"})

        restored = await auth_client.post(
            f"/api/v1/labs/{sample_lab.id}/snapshots/{snapshot_id}/restore",
            json={"create_safety_snapshot": True, "start_after_restore": False},
        )
        assert restored.status_code == 200
        assert restored.json()["name"] == "Sample Lab"

        snapshots = (await auth_client.get(f"/api/v1/labs/{sample_lab.id}/snapshots")).json()
        assert any(item["kind"] == "pre_restore" for item in snapshots)

    async def test_cannot_restore_into_a_running_lab(
        self, auth_client: AsyncClient, sample_lab: Lab, fake_docker
    ) -> None:
        created = await auth_client.post(
            f"/api/v1/labs/{sample_lab.id}/snapshots", json={"name": "snap"}
        )
        snapshot_id = created.json()["id"]

        await auth_client.post(f"/api/v1/labs/{sample_lab.id}/actions/start", json={})

        response = await auth_client.post(
            f"/api/v1/labs/{sample_lab.id}/snapshots/{snapshot_id}/restore", json={}
        )
        assert response.status_code == 409


class TestAuthorisation:
    async def test_student_cannot_create_a_lab(
        self, client: AsyncClient, student_user: User
    ) -> None:
        login = await client.post(
            "/api/v1/auth/login",
            json={"identifier": "student", "password": "TestPassw0rd!23"},
            headers={"X-Client-Type": "api"},
        )
        token = login.json()["access_token"]

        response = await client.post(
            "/api/v1/labs",
            json={"name": "Not Allowed"},
            headers={"Authorization": f"Bearer {token}", "X-Client-Type": "api"},
        )
        assert response.status_code == 403
        body = response.json()
        assert body["code"] == "permission_denied"
        assert body["required_permission"] == "lab:create"

    async def test_student_cannot_see_another_users_private_lab(
        self, client: AsyncClient, student_user: User, sample_lab: Lab
    ) -> None:
        """404 rather than 403 — revealing the lab exists is itself a leak."""
        login = await client.post(
            "/api/v1/auth/login",
            json={"identifier": "student", "password": "TestPassw0rd!23"},
            headers={"X-Client-Type": "api"},
        )
        token = login.json()["access_token"]

        response = await client.get(
            f"/api/v1/labs/{sample_lab.id}",
            headers={"Authorization": f"Bearer {token}", "X-Client-Type": "api"},
        )
        assert response.status_code == 404


# ------------------------------------------------------- network declarations


async def test_networks_spec_round_trips(auth_client: AsyncClient) -> None:
    """The isolation declaration must survive the API.

    Regression: `networks_spec` existed on the model and the lifecycle service
    read it, but no schema exposed it — so it could never be set, and any lab
    publishing a host port was permanently unstartable with no way to fix it.
    """
    created = await auth_client.post(
        "/api/v1/labs",
        json={
            "name": "Routed Lab",
            "networks_spec": [
                {"name": "dmz", "internal": False, "description": "Host-reachable"},
                {"name": "internal", "internal": True},
            ],
        },
    )
    assert created.status_code == 201, created.text

    spec = created.json()["networks_spec"]
    assert [(entry["name"], entry["internal"]) for entry in spec] == [
        ("dmz", False),
        ("internal", True),
    ]

    fetched = await auth_client.get(f"/api/v1/labs/{created.json()['id']}")
    assert fetched.json()["networks_spec"] == spec


async def test_networks_spec_can_be_updated(auth_client: AsyncClient) -> None:
    """Flipping a network to routed is how a user resolves the port trap."""
    created = await auth_client.post("/api/v1/labs", json={"name": "Toggle Lab"})
    lab_id = created.json()["id"]

    updated = await auth_client.patch(
        f"/api/v1/labs/{lab_id}",
        json={"networks_spec": [{"name": "labnet", "internal": False}]},
    )

    assert updated.status_code == 200, updated.text
    assert updated.json()["networks_spec"] == [
        {"name": "labnet", "internal": False, "subnet": None, "description": None}
    ]


async def test_duplicate_network_names_are_rejected(auth_client: AsyncClient) -> None:
    response = await auth_client.post(
        "/api/v1/labs",
        json={
            "name": "Duplicate Networks",
            "networks_spec": [{"name": "dmz"}, {"name": "DMZ"}],
        },
    )
    assert response.status_code == 422


async def test_networks_spec_defaults_to_empty(auth_client: AsyncClient) -> None:
    """An undeclared network is isolated, so an empty list is the safe default."""
    created = await auth_client.post("/api/v1/labs", json={"name": "Plain Lab"})
    assert created.json()["networks_spec"] == []
