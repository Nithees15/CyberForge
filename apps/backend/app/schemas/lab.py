# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Lab, service, template and snapshot schemas."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal

from pydantic import Field, ValidationInfo, field_validator, model_validator

from app.models.enums import (
    LabAction,
    LabCategory,
    LabDifficulty,
    LabStatus,
    LabVisibility,
    RestartPolicy,
    ServiceState,
    SnapshotKind,
    SnapshotStatus,
)
from app.schemas.common import SchemaBase, StrictSchemaBase

_ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SERVICE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")

#: MITRE ATT&CK technique id: `Txxxx` with an optional `.yyy` sub-technique.
#: Ids are stable across ATT&CK versions in a way technique *names* are not,
#: which is why only the id is ever stored.
_ATTACK_ID_RE = re.compile(r"^T\d{4}(\.\d{3})?$")
# Container image reference:  [registry[:port]/]name[:tag][@digest]
#
# Built from named parts rather than one opaque expression, because the registry
# port introduces a colon mid-string that a naive `name(:tag)?` pattern rejects
# — e.g. `registry.example.com:5000/team/app:1.2.3`.
_IMAGE_RE = re.compile(
    r"""^
    (?:(?P<registry>[a-zA-Z0-9][\w.\-]*(?::\d{1,5})?)/)?   # optional registry[:port]/
    (?P<name>[a-z0-9]+(?:[._\-/][a-z0-9]+)*)               # repository path
    (?::(?P<tag>[\w][\w.\-]{0,127}))?                      # optional :tag
    (?:@(?P<digest>sha256:[a-f0-9]{64}))?                  # optional @digest
    $""",
    re.VERBOSE,
)

MAX_SERVICES_PER_LAB = 20
MAX_ENV_VARS = 100


# --------------------------------------------------------------------- ports


class PortMapping(StrictSchemaBase):
    container: int = Field(ge=1, le=65535, description="Port inside the container.")
    host: int | None = Field(
        default=None,
        ge=1,
        le=65535,
        description="Host port to publish on. Omit to leave the port unpublished (internal only).",
    )
    protocol: str = Field(default="tcp", pattern="^(tcp|udp|sctp)$")
    description: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def _warn_on_privileged_host_port(self) -> PortMapping:
        # Publishing on a privileged host port requires root on Linux and is a
        # common source of confusing "permission denied" failures at start time.
        if self.host is not None and self.host < 1024:
            raise ValueError(f"Host port {self.host} is privileged (<1024); choose a port >= 1024")
        return self


class VolumeMount(StrictSchemaBase):
    source: str = Field(min_length=1, max_length=400)
    target: str = Field(min_length=1, max_length=400, description="Absolute path in the container.")
    type: str = Field(default="volume", pattern="^(volume|bind|tmpfs)$")
    mode: str = Field(default="rw", pattern="^(rw|ro)$")

    @field_validator("target")
    @classmethod
    def _absolute_target(cls, value: str) -> str:
        if not value.startswith("/"):
            raise ValueError("Volume target must be an absolute path")
        return value

    @model_validator(mode="after")
    def _restrict_bind_sources(self) -> VolumeMount:
        """Reject bind mounts of sensitive host paths.

        A lab that bind-mounts the Docker socket or /etc escapes every isolation
        boundary the platform provides, so those paths are refused outright.
        """
        if self.type != "bind":
            return self
        forbidden = ("/var/run/docker.sock", "/etc", "/root", "/proc", "/sys", "/boot", "/dev")
        normalized = self.source.replace("\\", "/").rstrip("/") or "/"
        for path in forbidden:
            if normalized == path or normalized.startswith(f"{path}/"):
                raise ValueError(
                    f"Bind-mounting '{self.source}' is not permitted; it would break lab isolation"
                )
        return self


class NetworkSpecEntry(StrictSchemaBase):
    """Declares one of a lab's networks.

    Isolation is declared here rather than inferred, because it is coupled to
    port publishing: Docker accepts a published port on an ``internal`` network
    and then never routes it, so the lab would start and silently not work
    (ADR-0033). A lab that needs a service reachable from the host must say so.
    """

    name: str = Field(min_length=1, max_length=64)
    internal: bool = Field(
        default=True,
        description="Isolated from the host. The right default for a security lab.",
    )
    subnet: str | None = Field(default=None, max_length=64)
    description: str | None = Field(default=None, max_length=200)

    @field_validator("name")
    @classmethod
    def _normalize(cls, value: str) -> str:
        candidate = value.strip().lower()
        if not candidate:
            raise ValueError("Network name must not be empty")
        return candidate


class HealthcheckSpec(StrictSchemaBase):
    test: list[str] = Field(
        default_factory=list, description='e.g. ["CMD", "curl", "-f", "http://localhost"]'
    )
    interval_seconds: int = Field(default=30, ge=1, le=3600)
    timeout_seconds: int = Field(default=5, ge=1, le=300)
    retries: int = Field(default=3, ge=1, le=20)
    start_period_seconds: int = Field(default=10, ge=0, le=3600)


class ServiceCapabilities(StrictSchemaBase):
    """Linux capability tuning.

    ``privileged`` is exposed because some network and kernel-exploitation labs
    genuinely require it, but it is off by default and the API layer requires an
    elevated permission to set it.
    """

    add: list[str] = Field(default_factory=list)
    drop: list[str] = Field(default_factory=lambda: ["ALL"])
    privileged: bool = False


# ------------------------------------------------------------------ services


class LabServiceBase(StrictSchemaBase):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    image: str = Field(min_length=1, max_length=400)
    command: str | None = Field(default=None, max_length=1000)
    entrypoint: str | None = Field(default=None, max_length=1000)
    working_dir: str | None = Field(default=None, max_length=400)
    user: str | None = Field(default=None, max_length=120)

    environment: dict[str, str] = Field(default_factory=dict)
    ports: list[PortMapping] = Field(default_factory=list)
    volumes: list[VolumeMount] = Field(default_factory=list)
    networks: list[str] = Field(default_factory=list)
    capabilities: ServiceCapabilities = Field(default_factory=ServiceCapabilities)
    healthcheck: HealthcheckSpec | None = None

    cpu_limit: float | None = Field(default=None, gt=0, le=64)
    memory_limit_mb: int | None = Field(default=None, ge=16, le=131_072)
    restart_policy: RestartPolicy = RestartPolicy.UNLESS_STOPPED
    position: int = Field(default=0, ge=0, le=999)
    is_entrypoint: bool = False

    @field_validator("name")
    @classmethod
    def _check_name(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not _SERVICE_NAME_RE.match(normalized):
            raise ValueError(
                "Service name must be lowercase alphanumeric, may contain '-' or '_', "
                "and must start with a letter or digit"
            )
        return normalized

    @field_validator("image")
    @classmethod
    def _check_image(cls, value: str) -> str:
        candidate = value.strip()
        if not _IMAGE_RE.match(candidate):
            raise ValueError(f"'{value}' is not a valid container image reference")
        return candidate

    @field_validator("environment")
    @classmethod
    def _check_environment(cls, value: dict[str, str]) -> dict[str, str]:
        if len(value) > MAX_ENV_VARS:
            raise ValueError(f"At most {MAX_ENV_VARS} environment variables are allowed")
        for key in value:
            if not _ENV_KEY_RE.match(key):
                raise ValueError(f"'{key}' is not a valid environment variable name")
        return value

    @model_validator(mode="after")
    def _no_duplicate_ports(self) -> LabServiceBase:
        published = [p.host for p in self.ports if p.host is not None]
        if len(published) != len(set(published)):
            raise ValueError("Two ports cannot be published on the same host port")
        targets = [v.target for v in self.volumes]
        if len(targets) != len(set(targets)):
            raise ValueError("Two volumes cannot mount at the same container path")
        return self


class LabServiceCreate(LabServiceBase):
    pass


class LabServiceUpdate(StrictSchemaBase):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    image: str | None = Field(default=None, min_length=1, max_length=400)
    command: str | None = Field(default=None, max_length=1000)
    entrypoint: str | None = Field(default=None, max_length=1000)
    working_dir: str | None = Field(default=None, max_length=400)
    user: str | None = Field(default=None, max_length=120)
    environment: dict[str, str] | None = None
    ports: list[PortMapping] | None = None
    volumes: list[VolumeMount] | None = None
    networks: list[str] | None = None
    capabilities: ServiceCapabilities | None = None
    healthcheck: HealthcheckSpec | None = None
    cpu_limit: float | None = Field(default=None, gt=0, le=64)
    memory_limit_mb: int | None = Field(default=None, ge=16, le=131_072)
    restart_policy: RestartPolicy | None = None
    position: int | None = Field(default=None, ge=0, le=999)
    is_entrypoint: bool | None = None


class ServiceEndpoint(SchemaBase):
    """An address this service is reachable on right now.

    Computed by the server, never inferred by a client: reachability depends on
    whether the carrying network is routed, which is the same coupling ADR-0033
    guards at start time. One implementation of that rule, not two.
    """

    url: str
    host_port: int
    container_port: int | None = None
    protocol: str = "tcp"


class LabServiceResponse(SchemaBase):
    id: str
    lab_id: str
    #: Empty unless the service is running on a routed network with a published
    #: host port — so the UI can offer a link only when one would actually work.
    endpoints: list[ServiceEndpoint] = Field(default_factory=list)
    name: str
    description: str | None = None
    image: str
    command: str | None = None
    entrypoint: str | None = None
    working_dir: str | None = None
    user: str | None = None
    environment: dict[str, Any] = Field(default_factory=dict)
    ports: list[dict[str, Any]] = Field(default_factory=list)
    volumes: list[dict[str, Any]] = Field(default_factory=list)
    networks: list[str] = Field(default_factory=list)
    capabilities: dict[str, Any] = Field(default_factory=dict)
    healthcheck: dict[str, Any] = Field(default_factory=dict)
    cpu_limit: float | None = None
    memory_limit_mb: int | None = None
    restart_policy: str
    position: int
    is_entrypoint: bool
    container_id: str | None = None
    container_name: str | None = None
    state: ServiceState
    health: str | None = None
    last_started_at: datetime | None = None
    last_exit_code: int | None = None
    created_at: datetime
    updated_at: datetime

    @field_validator(
        "environment", "ports", "volumes", "networks", "capabilities", "healthcheck", mode="before"
    )
    @classmethod
    def _empty_rather_than_null(cls, value: Any, info: ValidationInfo) -> Any:
        """Read a stored JSON ``null`` as the empty container.

        These columns are NOT NULL, but they are JSON columns — so a Python
        ``None`` is written as the JSON value ``null``, which the constraint
        accepts. Any row that acquired one that way used to fail response
        validation with a 500, making the service unreadable *and* unfixable
        through the API. The write path no longer produces them; this makes an
        existing one recoverable rather than fatal.
        """
        if value is not None:
            return value
        return {} if info.field_name in {"environment", "capabilities", "healthcheck"} else []


# ---------------------------------------------------------------------- labs


class LabBase(StrictSchemaBase):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=10_000)
    objective: str | None = Field(default=None, max_length=20_000)
    category: LabCategory = LabCategory.GENERAL
    difficulty: LabDifficulty = LabDifficulty.BEGINNER
    visibility: LabVisibility = LabVisibility.PRIVATE
    cpu_limit: float | None = Field(default=None, gt=0, le=64)
    memory_limit_mb: int | None = Field(default=None, ge=64, le=262_144)
    disk_limit_mb: int | None = Field(default=None, ge=64)
    auto_sleep_minutes: int | None = Field(
        default=None, ge=1, le=10_080, description="Sleep after N idle minutes. Null disables."
    )
    tags: list[str] = Field(default_factory=list, max_length=25)
    config: dict[str, Any] = Field(default_factory=dict)
    networks_spec: list[NetworkSpecEntry] = Field(
        default_factory=list,
        max_length=16,
        description="Network declarations. Undeclared networks default to isolated.",
    )

    @field_validator("networks_spec")
    @classmethod
    def _unique_networks(cls, value: list[NetworkSpecEntry]) -> list[NetworkSpecEntry]:
        names = [entry.name for entry in value]
        if len(names) != len(set(names)):
            raise ValueError("Network names must be unique within a lab")
        return value

    @field_validator("tags")
    @classmethod
    def _normalize_tags(cls, value: list[str]) -> list[str]:
        cleaned = [t.strip().lower() for t in value if t and t.strip()]
        for tag in cleaned:
            if len(tag) > 64:
                raise ValueError(f"Tag '{tag}' exceeds 64 characters")
        return list(dict.fromkeys(cleaned))


class LabCreate(LabBase):
    slug: str | None = Field(
        default=None,
        max_length=160,
        description="URL-safe identifier. Derived from the name when omitted.",
    )
    services: list[LabServiceCreate] = Field(default_factory=list, max_length=MAX_SERVICES_PER_LAB)
    template_id: str | None = None

    @model_validator(mode="after")
    def _unique_service_names(self) -> LabCreate:
        names = [service.name for service in self.services]
        if len(names) != len(set(names)):
            raise ValueError("Service names must be unique within a lab")
        entrypoints = [s for s in self.services if s.is_entrypoint]
        if len(entrypoints) > 1:
            raise ValueError("At most one service may be marked as the entrypoint")
        return self


class LabUpdate(StrictSchemaBase):
    networks_spec: list[NetworkSpecEntry] | None = Field(default=None, max_length=16)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=10_000)
    objective: str | None = Field(default=None, max_length=20_000)
    category: LabCategory | None = None
    difficulty: LabDifficulty | None = None
    visibility: LabVisibility | None = None
    cpu_limit: float | None = Field(default=None, gt=0, le=64)
    memory_limit_mb: int | None = Field(default=None, ge=64, le=262_144)
    disk_limit_mb: int | None = Field(default=None, ge=64)
    auto_sleep_minutes: int | None = Field(default=None, ge=1, le=10_080)
    tags: list[str] | None = Field(default=None, max_length=25)
    config: dict[str, Any] | None = None

    @field_validator("tags")
    @classmethod
    def _normalize_tags(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        cleaned = [t.strip().lower() for t in value if t and t.strip()]
        return list(dict.fromkeys(cleaned))


class LabCloneRequest(StrictSchemaBase):
    name: str | None = Field(
        default=None, max_length=200, description="Defaults to '<name> (copy)'."
    )
    slug: str | None = Field(default=None, max_length=160)
    include_snapshots: bool = False
    copy_tags: bool = True


class LabActionRequest(StrictSchemaBase):
    """Optional body for lifecycle endpoints."""

    force: bool = Field(default=False, description="Skip graceful shutdown where applicable.")
    reason: str | None = Field(default=None, max_length=500)


class TagResponse(SchemaBase):
    id: str
    name: str
    color: str
    description: str | None = None


class TagWithCount(TagResponse):
    lab_count: int = 0


class LabSummaryResponse(SchemaBase):
    """Lightweight lab representation used in lists — no services payload."""

    id: str
    slug: str
    name: str
    description: str | None = None
    status: LabStatus
    status_message: str | None = None
    category: str
    difficulty: str
    visibility: str
    owner_id: str
    owner_username: str | None = None
    service_count: int = 0
    tags: list[str] = Field(default_factory=list)
    is_favorite: bool = False
    memory_limit_mb: int | None = None
    cpu_limit: float | None = None
    last_activity_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class LabResponse(LabSummaryResponse):
    """Full lab detail, including services and the legal next actions."""

    objective: str | None = None
    template_id: str | None = None
    cloned_from_id: str | None = None
    disk_limit_mb: int | None = None
    auto_sleep_minutes: int | None = None
    started_at: datetime | None = None
    stopped_at: datetime | None = None
    slept_at: datetime | None = None
    archived_at: datetime | None = None
    total_runtime_seconds: int = 0
    revision: int = 1
    config: dict[str, Any] = Field(default_factory=dict)
    networks_spec: list[dict[str, Any]] = Field(default_factory=list)
    services: list[LabServiceResponse] = Field(default_factory=list)
    snapshot_count: int = 0
    #: Lifecycle verbs legal in the current state — the UI disables the rest.
    allowed_actions: list[LabAction] = Field(default_factory=list)


class LabStatusCounts(SchemaBase):
    draft: int = 0
    provisioning: int = 0
    running: int = 0
    sleeping: int = 0
    stopping: int = 0
    stopped: int = 0
    archived: int = 0
    error: int = 0


# ------------------------------------------------------------------ templates


class LabTemplateResponse(SchemaBase):
    id: str
    slug: str
    name: str
    summary: str | None = None
    description: str | None = None
    category: str
    difficulty: str
    icon: str | None = None
    version: str
    author: str | None = None
    is_builtin: bool
    source_plugin: str | None = None
    usage_count: int
    estimated_memory_mb: int | None = None
    estimated_duration_minutes: int | None = None
    tags: list[str] = Field(default_factory=list)
    attack: list[str] = Field(default_factory=list)
    service_count: int = 0
    created_at: datetime


class LabTemplateDetailResponse(LabTemplateResponse):
    spec: dict[str, Any] = Field(default_factory=dict)


# ------------------------------------------------------------- guided labs


class SuccessCheck(StrictSchemaBase):
    """A declarative check the platform can evaluate to grade a lab.

    Declarative on purpose: an arbitrary script would be a second remote-code
    path with none of `exec`'s gating, and a check that can run anything is a
    check nobody can audit. These four shapes cover what a training exercise
    actually asserts, and each is evaluated by the server against the lab's own
    containers.

    * ``http``      — request a path on a service and compare the status, and
      optionally look for a string in the body.
    * ``tcp``       — the port is open. Enough for "did you get the service up".
    * ``flag``      — the submitted value matches the lab's flag.
    * ``container`` — a named service is running.
    """

    type: Literal["http", "tcp", "flag", "container"]
    #: Lab-local service name the check runs against. Required except for `flag`.
    service: str | None = Field(default=None, max_length=120)
    port: int | None = Field(default=None, ge=1, le=65535)
    path: str = Field(default="/", max_length=400)
    expect_status: int | None = Field(default=None, ge=100, le=599)
    #: Case-sensitive substring the response body must contain.
    expect_body_contains: str | None = Field(default=None, max_length=400)
    #: For `flag`: the environment variable on the service holding the answer.
    value_env: str | None = Field(default=None, max_length=100)
    #: Shown when the check does not pass — the teaching moment.
    hint: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _coherent(self) -> SuccessCheck:
        if self.type in {"http", "tcp", "container"} and not self.service:
            raise ValueError(f"A '{self.type}' check needs a 'service' to run against")
        if self.type in {"http", "tcp"} and not self.port:
            raise ValueError(f"A '{self.type}' check needs a 'port'")
        if self.type == "flag" and not self.value_env:
            raise ValueError("A 'flag' check needs 'value_env' naming the variable holding it")
        return self


class VerifyRequest(StrictSchemaBase):
    #: Required when the check is of type `flag`; ignored otherwise.
    answer: str | None = Field(default=None, max_length=400)


class VerifyResponse(SchemaBase):
    passed: bool
    #: What was checked, in words, so a failure is diagnosable.
    detail: str
    check_type: str | None = None
    hint: str | None = None
    #: True when the lab declares no check — not a pass and not a failure.
    unverifiable: bool = False


class LabTemplateCreate(StrictSchemaBase):
    slug: str | None = Field(default=None, max_length=160)
    name: str = Field(min_length=1, max_length=200)
    summary: str | None = Field(default=None, max_length=500)
    description: str | None = None
    category: LabCategory = LabCategory.GENERAL
    difficulty: LabDifficulty = LabDifficulty.BEGINNER
    icon: str | None = Field(default=None, max_length=64)
    version: str = Field(default="1.0.0", max_length=32)
    spec: dict[str, Any] = Field(default_factory=dict)
    estimated_memory_mb: int | None = Field(default=None, ge=0)
    estimated_duration_minutes: int | None = Field(default=None, ge=0)
    tags: list[str] = Field(default_factory=list, max_length=25)
    attack: list[str] = Field(default_factory=list, max_length=40)

    @field_validator("attack")
    @classmethod
    def _attack_ids(cls, value: list[str]) -> list[str]:
        """Ids like ``T1190`` or ``T1558.003`` — never a technique name.

        Rejected loudly rather than normalised: a typo'd id silently dropped
        would leave a coverage view quietly under-reporting, which is worse
        than an import that fails and says why.
        """
        cleaned: list[str] = []
        for entry in value:
            candidate = entry.strip().upper()
            if not _ATTACK_ID_RE.match(candidate):
                raise ValueError(
                    f"'{entry}' is not an ATT&CK technique id — expected e.g. 'T1190' or 'T1558.003'"
                )
            if candidate not in cleaned:
                cleaned.append(candidate)
        return cleaned

    @field_validator("tags")
    @classmethod
    def _normalize_tags(cls, value: list[str]) -> list[str]:
        cleaned = [tag.strip().lower() for tag in value if tag and tag.strip()]
        return list(dict.fromkeys(cleaned))


class InstantiateTemplateRequest(StrictSchemaBase):
    name: str | None = Field(default=None, max_length=200)
    slug: str | None = Field(default=None, max_length=160)
    visibility: LabVisibility = LabVisibility.PRIVATE
    start_immediately: bool = False
    overrides: dict[str, Any] = Field(default_factory=dict)


# ------------------------------------------------------------------ snapshots


class SnapshotCreate(StrictSchemaBase):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    kind: SnapshotKind = SnapshotKind.MANUAL
    include_volume_data: bool = Field(
        default=False,
        description=(
            "Also capture the contents of each named volume. Requires the "
            "server-side `snapshot_volume_capture_enabled` setting and a running "
            "lab, since the data is read out of the live containers. Off by "
            "default: a lab volume can hold material gathered during an "
            "exercise, and copying it into object storage should be a choice."
        ),
    )


class SnapshotResponse(SchemaBase):
    id: str
    lab_id: str
    name: str
    description: str | None = None
    kind: str
    status: SnapshotStatus
    status_message: str | None = None
    lab_status_at_capture: str | None = None
    size_bytes: int
    checksum: str | None = None
    created_by_id: str | None = None
    restored_at: datetime | None = None
    restore_count: int = 0
    created_at: datetime
    #: False for every snapshot taken without `include_volume_data` — including
    #: every snapshot taken before volume capture existed, whose manifests have
    #: no such key.
    captures_volume_data: bool = False
    volume_archive_count: int = 0


class SnapshotDetailResponse(SnapshotResponse):
    manifest: dict[str, Any] = Field(default_factory=dict)
    storage_key: str | None = None


class SnapshotRestoreRequest(StrictSchemaBase):
    #: Take a safety snapshot of the current state before overwriting it.
    create_safety_snapshot: bool = True
    start_after_restore: bool = False
    restore_volume_data: bool = Field(
        default=False,
        description=(
            "Also put the captured volume archives back. Only meaningful for a "
            "snapshot taken with `include_volume_data`. The archives are "
            "unpacked into each container after it is created and before it "
            "starts, so they land on the next start rather than immediately."
        ),
    )


# ------------------------------------------------------------ import / export


class LabExportResponse(SchemaBase):
    """A portable, self-contained lab definition (ADR-0019 style, versioned)."""

    format_version: str = "1.0"
    exported_at: datetime
    exported_by: str | None = None
    lab: dict[str, Any]
    services: list[dict[str, Any]] = Field(default_factory=list)
    networks: list[dict[str, Any]] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    checksum: str | None = None


class LabImportRequest(StrictSchemaBase):
    format_version: str = "1.0"
    lab: dict[str, Any]
    services: list[dict[str, Any]] = Field(default_factory=list)
    networks: list[dict[str, Any]] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    #: Override the incoming name/slug to avoid collisions on re-import.
    new_name: str | None = Field(default=None, max_length=200)
    new_slug: str | None = Field(default=None, max_length=160)

    # ---------------------------------------------------- export provenance
    #
    # Accepted and ignored. `LabExportResponse` emits these three, and this
    # schema forbids extra keys — so a document produced by `GET
    # /labs/{id}/export` was rejected by `POST /labs/import` with three
    # `extra_forbidden` errors. CyberForge could not read its own export, and
    # the UI's import modal posts the parsed file verbatim, so every real
    # export failed.
    #
    # The checksum is deliberately *not* verified here. It is computed over
    # `json.dumps(..., sort_keys=True, default=str)` of the original document;
    # after a round trip through JSON and Pydantic the datetime no longer
    # serialises to the identical string, so recomputing it would reject valid
    # exports. Rejecting good documents is worse than not checking, and the
    # export is a local file the user already controls.
    exported_at: datetime | None = None
    exported_by: str | None = None
    checksum: str | None = None

    @field_validator("format_version")
    @classmethod
    def _supported_version(cls, value: str) -> str:
        if value.split(".")[0] != "1":
            raise ValueError(f"Unsupported export format version '{value}'; this build reads 1.x")
        return value
