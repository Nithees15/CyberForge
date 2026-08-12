# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Health, system, container, network, storage, report, plugin and AI endpoints."""

from __future__ import annotations

import pytest
from httpx import AsyncClient

from app.models import Lab

pytestmark = [pytest.mark.api, pytest.mark.asyncio]


class TestHealth:
    async def test_liveness_needs_no_auth(self, client: AsyncClient) -> None:
        response = await client.get("/health")
        assert response.status_code == 200
        assert response.json()["status"] == "ok"

    async def test_readiness_reports_components(self, client: AsyncClient) -> None:
        response = await client.get("/health/ready")
        assert response.status_code in (200, 503)
        body = response.json()
        names = {component["name"] for component in body["components"]}
        assert {"PostgreSQL", "Redis", "Docker", "Object storage", "AI"} <= names

    async def test_ai_is_always_reported_as_disabled(self, client: AsyncClient) -> None:
        body = (await client.get("/health/ready")).json()
        ai = next(c for c in body["components"] if c["name"] == "AI")
        assert ai["status"] == "disabled"


class TestMetrics:
    async def test_metrics_are_exposed_in_prometheus_format(self, client: AsyncClient) -> None:
        await client.get("/health")  # generate at least one observation
        response = await client.get("/metrics")
        assert response.status_code == 200
        assert "cyberforge_http_requests_total" in response.text
        assert "cyberforge_app_info" in response.text


class TestSystem:
    async def test_system_info_publishes_feature_flags(self, auth_client: AsyncClient) -> None:
        response = await auth_client.get("/api/v1/system/info")
        assert response.status_code == 200
        body = response.json()
        assert body["api_version"] == "v1"
        # The frontend hides whole sections based on these.
        assert body["features"]["ai"] is False
        assert "docker" in body["features"]

    async def test_resource_snapshot_is_populated(self, auth_client: AsyncClient) -> None:
        response = await auth_client.get("/api/v1/system/resources")
        assert response.status_code == 200
        body = response.json()
        assert body["memory"]["total_bytes"] > 0
        assert body["cpu"]["count_logical"] >= 1
        assert body["process"]["rss_bytes"] > 0

    async def test_availability_reports_headroom(self, auth_client: AsyncClient) -> None:
        response = await auth_client.get("/api/v1/system/resources/availability")
        assert response.status_code == 200
        body = response.json()
        assert "can_start_lab" in body
        assert body["memory_available_mb"] >= 0

    async def test_resource_history_is_disabled_by_default(self, auth_client: AsyncClient) -> None:
        """Off by default to keep the idle process free of background pollers."""
        response = await auth_client.get("/api/v1/system/resources/history")
        assert response.status_code == 200
        body = response.json()
        assert body["enabled"] is False
        assert body["points"] == []

    async def test_updates_never_contact_a_remote_server(self, auth_client: AsyncClient) -> None:
        response = await auth_client.get("/api/v1/system/updates")
        assert response.status_code == 200
        body = response.json()
        assert body["check_performed"] is False
        assert body["update_available"] is False


class TestDashboard:
    async def test_dashboard_aggregates_everything(
        self, auth_client: AsyncClient, sample_lab: Lab
    ) -> None:
        response = await auth_client.get("/api/v1/dashboard")
        assert response.status_code == 200
        body = response.json()
        assert body["labs_total"] == 1
        assert body["labs"]["draft"] == 1
        assert body["resources"]["memory"]["total_bytes"] > 0
        assert len(body["services"]) >= 5
        assert "availability" in body


class TestDockerDegradation:
    async def test_docker_info_reports_unavailability_cleanly(
        self, auth_client: AsyncClient, offline_docker
    ) -> None:
        response = await auth_client.get("/api/v1/docker/info")
        assert response.status_code == 200
        body = response.json()
        assert body["available"] is False
        assert body["server_error"]

    async def test_container_list_degrades_to_empty(
        self, auth_client: AsyncClient, offline_docker
    ) -> None:
        """A read must return an honest empty list, not an error."""
        response = await auth_client.get("/api/v1/containers")
        assert response.status_code == 200
        assert response.json() == []

    async def test_container_reads_work_with_the_fake_engine(
        self, auth_client: AsyncClient, sample_lab: Lab, fake_docker
    ) -> None:
        await auth_client.post(f"/api/v1/labs/{sample_lab.id}/actions/start", json={})
        response = await auth_client.get("/api/v1/containers")
        assert response.status_code == 200
        containers = response.json()
        assert len(containers) == 1
        assert containers[0]["managed"] is True
        assert containers[0]["lab_id"] == str(sample_lab.id)


class TestNetworks:
    async def test_create_network(self, auth_client: AsyncClient, fake_docker) -> None:
        response = await auth_client.post(
            "/api/v1/networks",
            json={"name": "test-net", "subnet": "172.29.0.0/24", "internal": True},
        )
        assert response.status_code == 201
        body = response.json()
        assert body["isolation_level"] == "isolated"
        assert body["is_provisioned"] is True

    async def test_overlapping_subnet_is_rejected(
        self, auth_client: AsyncClient, fake_docker
    ) -> None:
        await auth_client.post(
            "/api/v1/networks",
            json={"name": "net-a", "subnet": "172.30.0.0/16", "provision": False},
        )
        response = await auth_client.post(
            "/api/v1/networks",
            json={"name": "net-b", "subnet": "172.30.5.0/24", "provision": False},
        )
        assert response.status_code == 409
        assert "overlaps" in response.json()["detail"]

    async def test_firewall_rule_enforcement_is_labelled_honestly(
        self, auth_client: AsyncClient, fake_docker
    ) -> None:
        """An internal network genuinely enforces isolation; a routed one does not."""
        isolated = await auth_client.post(
            "/api/v1/networks",
            json={"name": "iso-net", "internal": True, "provision": False},
        )
        routed = await auth_client.post(
            "/api/v1/networks",
            json={"name": "routed-net", "internal": False, "provision": False},
        )

        iso_rule = await auth_client.post(
            f"/api/v1/networks/{isolated.json()['id']}/rules",
            json={"name": "allow-http", "protocol": "tcp", "port_range": "80"},
        )
        assert iso_rule.json()["enforcement"] == "docker_internal"

        routed_rule = await auth_client.post(
            f"/api/v1/networks/{routed.json()['id']}/rules",
            json={"name": "allow-http", "protocol": "tcp", "port_range": "80"},
        )
        assert routed_rule.json()["enforcement"] == "advisory"

    async def test_topology_graph(self, auth_client: AsyncClient, fake_docker) -> None:
        response = await auth_client.get("/api/v1/networks/topology")
        assert response.status_code == 200
        body = response.json()
        assert any(node["kind"] == "host" for node in body["nodes"])


class TestReports:
    @pytest.mark.parametrize("report_format", ["markdown", "html", "json"])
    async def test_lab_report_generates_in_every_format(
        self, auth_client: AsyncClient, sample_lab: Lab, report_format: str
    ) -> None:
        response = await auth_client.post(
            "/api/v1/reports",
            json={
                "kind": "lab_summary",
                "format": report_format,
                "lab_id": str(sample_lab.id),
                "store": False,
            },
        )
        assert response.status_code == 201
        body = response.json()
        assert body["status"] == "ready"
        assert body["size_bytes"] > 0
        assert body["rendered"]

    async def test_html_report_is_self_contained(
        self, auth_client: AsyncClient, sample_lab: Lab
    ) -> None:
        """It must open correctly offline — no CDN, no external stylesheet."""
        response = await auth_client.post(
            "/api/v1/reports",
            json={
                "kind": "lab_summary",
                "format": "html",
                "lab_id": str(sample_lab.id),
                "store": False,
            },
        )
        rendered = response.json()["rendered"]
        assert "<style>" in rendered
        assert "http://" not in rendered.replace("http://www.w3.org", "")
        assert "cdn." not in rendered

    async def test_lab_scoped_report_requires_a_lab(self, auth_client: AsyncClient) -> None:
        response = await auth_client.post(
            "/api/v1/reports", json={"kind": "lab_summary", "format": "json"}
        )
        assert response.status_code == 422

    async def test_system_status_report(self, auth_client: AsyncClient) -> None:
        response = await auth_client.post(
            "/api/v1/reports", json={"kind": "system_status", "format": "markdown", "store": False}
        )
        assert response.status_code == 201
        assert "# " in response.json()["rendered"]


class TestStorage:
    async def test_usage_reports_the_active_backend(self, auth_client: AsyncClient) -> None:
        response = await auth_client.get("/api/v1/storage/usage")
        assert response.status_code == 200
        body = response.json()
        assert body["backend"] == "filesystem"
        assert body["backend_available"] is True

    async def test_upload_and_download_round_trip(self, auth_client: AsyncClient) -> None:
        upload = await auth_client.post(
            "/api/v1/storage/upload",
            files={"file": ("notes.txt", b"lab notes content", "text/plain")},
            data={"kind": "upload"},
        )
        assert upload.status_code == 201
        body = upload.json()
        assert body["filename"] == "notes.txt"
        assert body["size_bytes"] == len(b"lab notes content")

        download = await auth_client.get(f"/api/v1/storage/{body['id']}/download")
        assert download.status_code == 200
        assert download.content == b"lab notes content"

    async def test_platform_owned_kinds_cannot_be_uploaded(self, auth_client: AsyncClient) -> None:
        response = await auth_client.post(
            "/api/v1/storage/upload",
            files={"file": ("fake.json", b"{}", "application/json")},
            data={"kind": "snapshot"},
        )
        assert response.status_code == 403

    async def test_filename_traversal_is_sanitised(self, auth_client: AsyncClient) -> None:
        """A crafted filename must not influence the object key path."""
        response = await auth_client.post(
            "/api/v1/storage/upload",
            files={"file": ("../../etc/passwd", b"x", "text/plain")},
            data={"kind": "upload"},
        )
        assert response.status_code == 201
        body = response.json()
        assert ".." not in body["object_key"]
        assert body["filename"] == "passwd"


class TestPlugins:
    async def test_marketplace_is_explicitly_local_only(self, auth_client: AsyncClient) -> None:
        response = await auth_client.get("/api/v1/plugins/marketplace")
        assert response.status_code == 200
        body = response.json()
        assert body["remote_enabled"] is False
        assert body["source"] == "local"

    async def test_runtime_info_is_available(self, auth_client: AsyncClient) -> None:
        response = await auth_client.get("/api/v1/plugins/runtime")
        assert response.status_code == 200
        assert response.json()["api_version"] == "1.0"

    @pytest.mark.parametrize("directory", ["../escape", "..", "a/b", "/etc"])
    async def test_path_traversal_in_install_is_rejected(
        self, auth_client: AsyncClient, directory: str
    ) -> None:
        response = await auth_client.post("/api/v1/plugins", json={"directory": directory})
        assert response.status_code in (400, 422)


class TestAI:
    async def test_ai_status_reports_nothing_is_implemented(self, auth_client: AsyncClient) -> None:
        """v1 ships no AI at all — the endpoint exists to say so, in a structured way."""
        response = await auth_client.get("/api/v1/ai/status")
        assert response.status_code == 200
        body = response.json()
        assert body["enabled"] is False
        assert body["reachable"] is False
        assert body["provider"] == "null"
        assert body["capabilities"]
        assert all(capability["implemented"] is False for capability in body["capabilities"])


class TestOpenApi:
    async def test_schema_is_generated(self, client: AsyncClient) -> None:
        response = await client.get("/api/v1/openapi.json")
        assert response.status_code == 200
        schema = response.json()
        assert schema["info"]["title"].startswith("CyberForge")
        assert len(schema["paths"]) > 50
        assert "BearerAuth" in schema["components"]["securitySchemes"]

    async def test_every_route_is_tagged(self, client: AsyncClient) -> None:
        schema = (await client.get("/api/v1/openapi.json")).json()
        for path, operations in schema["paths"].items():
            for method, operation in operations.items():
                if method in {"get", "post", "patch", "put", "delete"}:
                    assert operation.get("tags"), f"{method.upper()} {path} has no tag"


class TestErrorContract:
    async def test_404_uses_problem_json(self, auth_client: AsyncClient) -> None:
        response = await auth_client.get("/api/v1/does-not-exist")
        assert response.status_code == 404
        assert response.headers["content-type"].startswith("application/problem+json")
        body = response.json()
        assert {"type", "title", "status", "detail", "code"} <= set(body)

    async def test_validation_errors_are_field_scoped(self, auth_client: AsyncClient) -> None:
        response = await auth_client.post("/api/v1/labs", json={})
        assert response.status_code == 422
        body = response.json()
        assert body["code"] == "validation_error"
        assert body["errors"]
        assert "field" in body["errors"][0]
