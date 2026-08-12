# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Schema validation — the input boundary that keeps bad data out of the domain."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.schemas.auth import RegisterRequest, validate_password_strength
from app.schemas.lab import LabCreate, LabServiceCreate, PortMapping, VolumeMount
from app.schemas.network import NetworkCreate, validate_cidr
from app.schemas.plugin import PluginManifest
from app.schemas.storage import UploadMetadata

pytestmark = pytest.mark.unit


class TestPasswordPolicy:
    @pytest.mark.parametrize(
        "password",
        ["short", "alllowercaseletters", "ALLUPPERCASELETTERS", "123456789012345", "password"],
    )
    def test_weak_passwords_are_rejected(self, password: str) -> None:
        with pytest.raises(ValueError):
            validate_password_strength(password)

    @pytest.mark.parametrize(
        "password", ["Tr0ub4dor&3xyz!", "Correct-Horse-9-Battery", "S3cure!PassPhrase"]
    )
    def test_strong_passwords_are_accepted(self, password: str) -> None:
        assert validate_password_strength(password) == password

    def test_common_passwords_are_denied(self) -> None:
        with pytest.raises(ValueError, match="too common"):
            validate_password_strength("changeme123")

    def test_surrounding_whitespace_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="whitespace"):
            validate_password_strength("  Tr0ub4dor&3xyz!  ")

    def test_password_cannot_contain_the_username(self) -> None:
        with pytest.raises(ValidationError):
            RegisterRequest(
                email="alice@example.com",
                username="alice",
                password="Alice-Password-99!",
            )

    def test_valid_registration_normalises_identity(self) -> None:
        request = RegisterRequest(
            email="  Alice@Example.COM ",
            username="AliceW",
            password="Tr0ub4dor&3xyz!",
        )
        assert request.email == "alice@example.com"
        assert request.username == "alicew"


class TestServiceValidation:
    def test_privileged_host_ports_are_rejected(self) -> None:
        """Binding below 1024 needs root and is a common confusing failure."""
        with pytest.raises(ValidationError, match="privileged"):
            PortMapping(container=80, host=80)

    def test_unprivileged_host_ports_are_accepted(self) -> None:
        assert PortMapping(container=80, host=8080).host == 8080

    def test_unpublished_ports_are_allowed(self) -> None:
        assert PortMapping(container=80).host is None

    @pytest.mark.parametrize(
        "source", ["/var/run/docker.sock", "/etc", "/etc/shadow", "/root/.ssh", "/proc/self"]
    )
    def test_dangerous_bind_mounts_are_rejected(self, source: str) -> None:
        """Bind-mounting these would escape every isolation boundary."""
        with pytest.raises(ValidationError, match="not permitted"):
            VolumeMount(source=source, target="/mnt", type="bind")

    def test_named_volumes_are_unaffected_by_the_bind_guard(self) -> None:
        assert VolumeMount(source="etc", target="/mnt", type="volume").source == "etc"

    def test_relative_volume_targets_are_rejected(self) -> None:
        with pytest.raises(ValidationError, match="absolute"):
            VolumeMount(source="data", target="relative/path")

    def test_invalid_image_references_are_rejected(self) -> None:
        for image in ["", "not a valid image", "-leading-dash"]:
            with pytest.raises(ValidationError):
                LabServiceCreate(name="svc", image=image)

    @pytest.mark.parametrize(
        "image",
        [
            "alpine",
            "alpine:3.20",
            "registry.example.com:5000/team/app:1.2.3",
            "nginx@sha256:" + "a" * 64,
        ],
    )
    def test_valid_image_references_are_accepted(self, image: str) -> None:
        assert LabServiceCreate(name="svc", image=image).image == image

    def test_service_names_are_normalised(self) -> None:
        assert LabServiceCreate(name="  Web-Server  ", image="alpine").name == "web-server"

    def test_invalid_environment_variable_names_are_rejected(self) -> None:
        with pytest.raises(ValidationError):
            LabServiceCreate(name="svc", image="alpine", environment={"not-valid": "x"})

    def test_duplicate_host_ports_within_a_service_are_rejected(self) -> None:
        with pytest.raises(ValidationError, match="same host port"):
            LabServiceCreate(
                name="svc",
                image="alpine",
                ports=[{"container": 80, "host": 8080}, {"container": 443, "host": 8080}],
            )

    def test_duplicate_mount_targets_are_rejected(self) -> None:
        with pytest.raises(ValidationError, match="same container path"):
            LabServiceCreate(
                name="svc",
                image="alpine",
                volumes=[
                    {"source": "a", "target": "/data"},
                    {"source": "b", "target": "/data"},
                ],
            )

    def test_capabilities_drop_all_by_default(self) -> None:
        """Least privilege must be what you get without asking."""
        service = LabServiceCreate(name="svc", image="alpine")
        assert service.capabilities.drop == ["ALL"]
        assert service.capabilities.privileged is False


class TestLabValidation:
    def test_duplicate_service_names_are_rejected(self) -> None:
        with pytest.raises(ValidationError, match="unique"):
            LabCreate(
                name="Lab",
                services=[
                    {"name": "web", "image": "alpine"},
                    {"name": "web", "image": "nginx"},
                ],
            )

    def test_only_one_entrypoint_is_allowed(self) -> None:
        with pytest.raises(ValidationError, match="entrypoint"):
            LabCreate(
                name="Lab",
                services=[
                    {"name": "a", "image": "alpine", "is_entrypoint": True},
                    {"name": "b", "image": "alpine", "is_entrypoint": True},
                ],
            )

    def test_tags_are_normalised_and_deduplicated(self) -> None:
        lab = LabCreate(name="Lab", tags=["  Web ", "WEB", "network", "network"])
        assert lab.tags == ["web", "network"]

    def test_unknown_fields_are_rejected(self) -> None:
        """Strict inputs turn a client typo into a 422 instead of silence."""
        with pytest.raises(ValidationError):
            LabCreate(name="Lab", notafield="value")

    def test_defaults_are_conservative(self) -> None:
        lab = LabCreate(name="Lab")
        assert lab.visibility.value == "private"
        assert lab.difficulty.value == "beginner"


class TestNetworkValidation:
    def test_valid_cidr_is_normalised(self) -> None:
        assert validate_cidr("172.28.0.5/24") == "172.28.0.0/24"

    @pytest.mark.parametrize("cidr", ["127.0.0.0/8", "169.254.0.0/16", "224.0.0.0/4"])
    def test_reserved_ranges_are_rejected(self, cidr: str) -> None:
        with pytest.raises(ValueError):
            validate_cidr(cidr)

    def test_oversized_subnets_are_rejected(self) -> None:
        with pytest.raises(ValueError, match="too large"):
            validate_cidr("10.0.0.0/4")

    def test_undersized_subnets_are_rejected(self) -> None:
        with pytest.raises(ValueError, match="too small"):
            validate_cidr("192.168.1.0/31")

    def test_gateway_must_be_inside_the_subnet(self) -> None:
        with pytest.raises(ValidationError, match="not inside"):
            NetworkCreate(name="net", subnet="172.28.0.0/24", gateway="10.0.0.1")

    def test_matching_gateway_is_accepted(self) -> None:
        network = NetworkCreate(name="net", subnet="172.28.0.0/24", gateway="172.28.0.1")
        assert network.gateway == "172.28.0.1"

    def test_networks_are_isolated_by_default(self) -> None:
        assert NetworkCreate(name="net").internal is True


class TestPluginManifest:
    def test_capability_without_declaration_is_rejected(self) -> None:
        with pytest.raises(ValidationError, match="Manifest inconsistency"):
            PluginManifest(slug="demo-plugin", name="Demo", capabilities=["routes"])

    def test_routes_require_a_backend_module(self) -> None:
        with pytest.raises(ValidationError, match="backend_module"):
            PluginManifest(
                slug="demo-plugin",
                name="Demo",
                capabilities=["routes"],
                routes={"mount_path": "x"},
            )

    def test_consistent_manifest_is_accepted(self) -> None:
        manifest = PluginManifest(
            slug="demo-plugin",
            name="Demo",
            version="1.2.3",
            capabilities=["backend_module", "routes"],
            backend_module="backend",
            routes={"mount_path": "hello"},
        )
        assert manifest.routes is not None
        assert manifest.routes.mount_path == "/hello"

    def test_invalid_semver_is_rejected(self) -> None:
        with pytest.raises(ValidationError, match="semver"):
            PluginManifest(slug="demo-plugin", name="Demo", version="one")

    def test_mount_path_cannot_traverse(self) -> None:
        with pytest.raises(ValidationError):
            PluginManifest(
                slug="demo-plugin",
                name="Demo",
                capabilities=["backend_module", "routes"],
                backend_module="backend",
                routes={"mount_path": "../escape"},
            )

    def test_backend_module_must_be_a_module_path(self) -> None:
        with pytest.raises(ValidationError):
            PluginManifest(slug="demo-plugin", name="Demo", backend_module="../../etc/passwd")


class TestUploadMetadata:
    @pytest.mark.parametrize("kind", ["snapshot", "report", "plugin_package", "backup"])
    def test_platform_owned_classifications_cannot_be_uploaded(self, kind: str) -> None:
        """Forging these would corrupt storage accounting and the snapshot inventory."""
        with pytest.raises(ValidationError, match="created by the platform"):
            UploadMetadata(kind=kind)

    @pytest.mark.parametrize("kind", ["upload", "lab_file", "import"])
    def test_user_classifications_are_accepted(self, kind: str) -> None:
        assert UploadMetadata(kind=kind).kind.value == kind
