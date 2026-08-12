# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Application configuration.

All settings are sourced from environment variables prefixed with ``CYBERFORGE_``
(or their conventional unprefixed names for third-party services such as
``POSTGRES_USER``). Every value has a development-safe default so the stack boots
with no manual configuration — see ``.env.example`` for the full contract.

The settings object is constructed exactly once and cached; import
:func:`get_settings` rather than instantiating :class:`Settings` directly.
"""

from __future__ import annotations

import secrets
from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field, computed_field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parents[2]


def _repo_root() -> Path:
    """The repository root when running from a checkout; the backend root otherwise.

    In a checkout the backend sits at ``apps/backend``, so the root is two levels
    above it. The image has no such ancestry — the application is copied to
    ``/app`` — and walking a fixed four levels up from ``config.py`` ran off the
    top of the filesystem and raised ``IndexError`` at import time. That killed
    the container before a single setting could be read, so the whole compose
    deployment could never start.
    """
    if len(BACKEND_ROOT.parents) < 2:
        return BACKEND_ROOT
    candidate = BACKEND_ROOT.parents[1]
    return candidate if (candidate / "apps" / "backend").is_dir() else BACKEND_ROOT


REPO_ROOT = _repo_root()


class Environment(StrEnum):
    """Deployment environment. Controls doc exposure and safety defaults."""

    DEVELOPMENT = "development"
    STAGING = "staging"
    PRODUCTION = "production"
    TEST = "test"


#: A list settable as a comma-separated string.
#
# ``NoDecode`` is essential: without it pydantic-settings tries to JSON-decode
# any complex-typed value coming from a dotenv file *before* field validators
# run, so `CYBERFORGE_CORS_ORIGINS=http://a,http://b` raises a SettingsError
# rather than reaching `_split_csv`. That would break the documented
# `cp .env.example .env` flow on the very first boot.
CsvList = Annotated[list[str], NoDecode, Field(default_factory=list)]


def _default_docker_host() -> str:
    """Pick the Docker endpoint appropriate to the host platform.

    ``docker-py`` talks to a Unix socket on Linux/macOS. On Windows the ``socket``
    module has no ``AF_UNIX``, so a ``unix://`` URL fails with a confusing
    ``AttributeError`` — the named pipe is required instead.
    """
    import sys  # noqa: PLC0415

    if sys.platform == "win32":
        return "npipe:////./pipe/docker_engine"
    return "unix:///var/run/docker.sock"


def _split_csv(value: Any) -> Any:
    """Accept both ``a,b,c`` strings and real lists for list-typed settings."""
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return []
        if stripped.startswith("["):  # already JSON — let pydantic handle it
            return value
        return [item.strip() for item in stripped.split(",") if item.strip()]
    return value


class Settings(BaseSettings):
    """Root settings object."""

    model_config = SettingsConfigDict(
        env_prefix="CYBERFORGE_",
        env_file=(REPO_ROOT / ".env", BACKEND_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # ------------------------------------------------------------------ general
    project_name: str = "CyberForge"
    version: str = "1.0.0"
    env: Environment = Environment.DEVELOPMENT
    debug: bool = True
    api_v1_prefix: str = "/api/v1"
    log_level: str = "INFO"
    log_format: Literal["console", "json"] = "console"
    cors_origins: CsvList = Field(
        default_factory=lambda: [
            "http://localhost:5173",
            "http://localhost:3000",
            "http://127.0.0.1:5173",
        ]
    )

    # ------------------------------------------------------------------ secrets
    secret_key: str = Field(default_factory=lambda: secrets.token_urlsafe(64))
    jwt_algorithm: str = "HS256"
    access_token_ttl_seconds: int = 900
    refresh_token_ttl_seconds: int = 1_209_600
    refresh_cookie_name: str = "cyberforge_refresh"
    refresh_cookie_secure: bool = False
    refresh_cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    csrf_cookie_name: str = "cyberforge_csrf"
    csrf_header_name: str = "X-CSRF-Token"
    csrf_enabled: bool = True

    # ---------------------------------------------------------------- bootstrap
    bootstrap_enabled: bool = True
    bootstrap_admin_email: str = "admin@cyberforge.local"
    bootstrap_admin_username: str = "admin"
    bootstrap_admin_password: str = "ChangeMe!2024"

    # ----------------------------------------------------------------- database
    database_url: str = ""
    db_pool_size: int = 5
    db_max_overflow: int = 5
    db_pool_recycle_seconds: int = 1800
    db_echo: bool = False

    postgres_user: str = Field(default="cyberforge", validation_alias="POSTGRES_USER")
    postgres_password: str = Field(default="cyberforge", validation_alias="POSTGRES_PASSWORD")
    postgres_db: str = Field(default="cyberforge", validation_alias="POSTGRES_DB")
    postgres_host: str = Field(default="localhost", validation_alias="POSTGRES_HOST")
    postgres_port: int = Field(default=5432, validation_alias="POSTGRES_PORT")

    # -------------------------------------------------------------------- redis
    redis_url: str = "redis://localhost:6379/0"
    redis_optional: bool = True
    cache_default_ttl_seconds: int = 30

    # ----------------------------------------------------------------- storage
    storage_backend: Literal["s3", "filesystem"] = "s3"
    storage_local_path: str = "/var/lib/cyberforge/storage"
    s3_endpoint: str = "localhost:9000"
    s3_access_key: str = "cyberforge"
    s3_secret_key: str = "cyberforge123"
    s3_bucket: str = "cyberforge"
    s3_secure: bool = False
    upload_max_bytes: int = 512 * 1024 * 1024  # 512 MiB

    # ---------------------------------------------------------------- registry
    #: Image search. A convenience for authoring, and the only outbound call the
    #: platform makes on its own behalf — so it is switchable off for an
    #: air-gapped install, and every request still goes through the SSRF guard.
    registry_search_enabled: bool = True
    registry_search_url: str = "https://hub.docker.com"
    registry_search_timeout_seconds: float = 10.0
    registry_search_cache_ttl_seconds: int = 3600

    # ------------------------------------------------------------------ docker
    docker_enabled: bool = True
    #: Platform-appropriate default. Linux/macOS use the Unix socket; Windows has
    #: no AF_UNIX support in docker-py, so the named pipe is the only option
    #: there. An explicit CYBERFORGE_DOCKER_HOST always wins.
    docker_host: str = Field(default_factory=lambda: _default_docker_host())
    docker_timeout_seconds: int = 15
    docker_label_namespace: str = "io.cyberforge"
    #: Non-interactive container exec is a remote-code-execution surface; see ADR-0023.
    docker_exec_enabled: bool = False

    # --------------------------------------------------------------- terminals
    #: A full interactive shell in a lab container. Strictly more capability
    #: than `docker_exec_enabled`'s one-shot command, so it has its own switch
    #: and requires that one too — a terminal is exec with persistence, and an
    #: operator who disabled exec did not mean "except the good version".
    terminal_enabled: bool = False
    #: Idle time before a session is closed. A forgotten tab holds a pty, a
    #: thread and a socket open indefinitely otherwise.
    terminal_idle_timeout_seconds: int = 900
    #: Hard ceiling regardless of activity. `yes > /dev/null` is not idle.
    terminal_max_duration_seconds: int = 14400
    #: Concurrent sessions per user. The WebSocket path runs under no rate
    #: limiter (ADR-0057), so this is the only thing bounding a user's fan-out.
    terminal_max_sessions_per_user: int = 5
    #: How long a minted ticket stays redeemable. The gap between minting and
    #: opening the socket is a page transition, not a session.
    terminal_ticket_ttl_seconds: int = 30
    #: Record terminal output to a replayable asciicast.
    terminal_recording_enabled: bool = True
    #: Recording *input* captures passwords typed into `su`, `ssh` and `mysql`.
    #: Off unless deliberately turned on, and the UI warns when it is (ADR-0058).
    terminal_record_input: bool = False

    # ------------------------------------------------------------ image build
    #: Building an image runs `RUN` instructions **as root on the Docker
    #: daemon's host**. That is arbitrary code execution with more privilege
    #: than any lab container has, so it is off until an operator turns it on,
    #: needs the `image:build` permission (instructor+, deliberately not
    #: researcher), and writes an audit record (ADR-0054).
    image_build_enabled: bool = False
    #: Wall-clock ceiling for one build. Also the job's lease, so a build that
    #: hangs is reclaimed rather than pinning a worker forever.
    image_build_timeout_seconds: int = 1800
    #: Total size of the synthesised build context — the Dockerfile plus any
    #: inline files. There is no directory upload; a path on the author's
    #: laptop is not on the server.
    image_build_max_context_bytes: int = 5 * 1024 * 1024
    #: Log is truncated past this, with a marker. An unbounded `RUN` can emit
    #: hundreds of megabytes, and the log lives in a database column.
    image_build_max_log_bytes: int = 2 * 1024 * 1024

    # ---------------------------------------------------------------- exposure
    #: Publishing a lab service to the host opens a hole in the isolation
    #: default (ADR-0033), so it is off unless an operator turns it on.
    exposure_enabled: bool = False
    #: Default and ceiling for how long an exposure lasts. A time-boxed hole
    #: that never expires is just a hole.
    exposure_default_ttl_minutes: int = 60
    exposure_max_ttl_minutes: int = 1440

    # --------------------------------------------------------------- workbench
    #: The HTTP payload workbench. On by default: it runs requests from *inside*
    #: the lab, so it opens nothing the lab did not already expose to itself.
    workbench_enabled: bool = True

    # ---------------------------------------------------------------- snapshots
    #: Capturing volume contents reads whatever a lab wrote to disk into the API
    #: process and then into object storage. That is a data-handling decision an
    #: operator should make deliberately — a lab volume can hold credentials
    #: harvested during an exercise — so it is off until asked for, and opt-in
    #: again per snapshot even once enabled.
    snapshot_volume_capture_enabled: bool = False
    #: Hard ceiling per volume, enforced while streaming rather than after, so a
    #: large volume is refused instead of being buffered into memory first.
    snapshot_max_volume_bytes: int = 256 * 1024 * 1024
    #: Ceiling across every volume in one snapshot.
    snapshot_max_total_volume_bytes: int = 1024 * 1024 * 1024

    # ------------------------------------------------------------------ metrics
    metrics_enabled: bool = True
    metrics_path: str = "/metrics"
    metrics_cache_ttl_seconds: float = 3.0
    metrics_disk_paths: CsvList = Field(default_factory=lambda: ["/"])
    resource_history_enabled: bool = False
    resource_history_interval_seconds: int = 60
    resource_history_retention_hours: int = 48

    # -------------------------------------------------------------- rate limits
    rate_limit_enabled: bool = True
    rate_limit_default: str = "300/minute"
    rate_limit_auth: str = "10/minute"
    rate_limit_mutation: str = "60/minute"

    # ------------------------------------------------------------------ plugins
    plugins_enabled: bool = True
    plugins_dir: str = str(REPO_ROOT / "plugins")
    plugins_autoload: bool = True
    plugins_allow_external_paths: bool = False

    # ---------------------------------------------------------------- MFA/SSO
    mfa_required_globally: bool = False
    #: Administrators hold root-equivalent power via the Docker socket, so
    #: requiring a second factor for them specifically is the sensible default.
    mfa_enforce_for_admins: bool = False
    mfa_issuer: str = "CyberForge"
    sso_enabled: bool = False
    #: Where the IdP redirects back to. Must match the provider's registration.
    sso_redirect_base_url: str = "http://localhost:8000"
    #: When true, local password login is refused for federated accounts.
    sso_enforce_for_federated: bool = True

    # ------------------------------------------------------------- sessions
    session_absolute_timeout_seconds: int = 0  # 0 disables the ceiling
    session_idle_timeout_seconds: int = 0
    max_concurrent_sessions: int = 0  # 0 means unlimited

    # ------------------------------------------------------------ background
    jobs_enabled: bool = True
    #: Worker poll interval. The queue is PostgreSQL-backed (see models/ops.py),
    #: so this is a real database round-trip — do not set it aggressively low.
    jobs_poll_interval_seconds: float = 2.0
    jobs_batch_size: int = 5
    jobs_lease_seconds: int = 300
    jobs_retention_hours: int = 168
    #: Run the worker in-process alongside the API. Set false when running a
    #: dedicated worker container (`python -m app.cli worker`).
    jobs_run_in_api: bool = True

    # ------------------------------------------------------ outbound requests
    #: Permit server-side requests (webhooks, OIDC discovery) to private,
    #: loopback and link-local addresses. Off by default: enabling it turns any
    #: user who can register a webhook into a proxy for everything this host can
    #: reach, including cloud instance metadata.
    allow_private_outbound_requests: bool = False

    # -------------------------------------------------------------- webhooks
    webhooks_enabled: bool = True
    webhook_timeout_seconds: int = 10
    #: Auto-disable a webhook after this many consecutive failures, so a dead
    #: endpoint cannot generate unbounded retry work forever.
    webhook_failure_threshold: int = 20
    webhook_delivery_retention_days: int = 14

    # ------------------------------------------------------- image scanning
    image_scanning_enabled: bool = False
    image_scanner: str = "trivy"
    image_scan_timeout_seconds: int = 300
    #: Refuse to start a lab whose image has a vulnerability at or above this
    #: severity. Empty string disables blocking (scan results are advisory).
    image_scan_block_severity: str = ""
    image_scan_cache_hours: int = 24

    # ------------------------------------------------------------- quotas
    quota_max_labs_per_user: int = 0  # 0 means unlimited
    quota_max_running_labs_per_user: int = 0
    quota_max_memory_mb_per_user: int = 0
    quota_max_storage_mb_per_user: int = 0

    # ---------------------------------------------------------- observability
    tracing_enabled: bool = False
    otlp_endpoint: str = ""
    tracing_sample_ratio: float = 1.0
    service_name: str = "cyberforge-backend"

    # ----------------------------------------------------------------- audit
    #: Hash-chain audit entries so tampering is detectable (ADR-0039).
    audit_hash_chain_enabled: bool = True

    # ----------------------------------------------------------------------- AI
    # Reserved. No AI implementation exists in v1 — see ADR-0018.
    ai_enabled: bool = False
    ai_provider: str = "null"
    ai_base_url: str = ""
    ai_model: str = ""

    # ------------------------------------------------------------- validators --
    _split = field_validator("cors_origins", "metrics_disk_paths", mode="before")(_split_csv)

    @field_validator("log_level")
    @classmethod
    def _upper_log_level(cls, value: str) -> str:
        level = value.upper()
        if level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError(f"invalid log level: {value}")
        return level

    @field_validator("secret_key")
    @classmethod
    def _reject_short_secret(cls, value: str) -> str:
        if len(value) < 32:
            raise ValueError("CYBERFORGE_SECRET_KEY must be at least 32 characters")
        return value

    # ------------------------------------------------------------- computed ----
    @computed_field  # type: ignore[prop-decorator]
    @property
    def sqlalchemy_url(self) -> str:
        """Async SQLAlchemy DSN, assembled from parts when not given explicitly."""
        if self.database_url:
            return self.database_url
        return (
            f"postgresql+asyncpg://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @computed_field  # type: ignore[prop-decorator]
    @property
    def alembic_url(self) -> str:
        """Synchronous DSN for Alembic's offline/online migration runner."""
        return self.sqlalchemy_url.replace("+asyncpg", "").replace("+aiosqlite", "")

    @computed_field  # type: ignore[prop-decorator]
    @property
    def is_production(self) -> bool:
        return self.env is Environment.PRODUCTION

    @computed_field  # type: ignore[prop-decorator]
    @property
    def is_testing(self) -> bool:
        return self.env is Environment.TEST

    @computed_field  # type: ignore[prop-decorator]
    @property
    def docs_enabled(self) -> bool:
        """Interactive API docs are hidden in production (ADR-0020)."""
        return not self.is_production

    @computed_field  # type: ignore[prop-decorator]
    @property
    def plugins_path(self) -> Path:
        return Path(self.plugins_dir).resolve()

    def masked(self) -> dict[str, Any]:
        """Settings dump safe to log or return over the API."""
        secret_fields = {
            "secret_key",
            "postgres_password",
            "s3_secret_key",
            "s3_access_key",
            "bootstrap_admin_password",
            "database_url",
            "redis_url",
        }
        data = self.model_dump(mode="json")
        for key in secret_fields:
            if data.get(key):
                data[key] = "***redacted***"
        return data


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings singleton."""
    return Settings()


settings = get_settings()
