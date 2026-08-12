# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Domain enumerations.

All enums are ``StrEnum`` and are persisted as VARCHAR rather than native
database enum types. Native enums require a migration to add a value, which is
hostile to a plugin-extensible platform; a CHECK-free VARCHAR plus validation at
the Pydantic boundary gives the same safety with none of the rigidity.
"""

from __future__ import annotations

from enum import StrEnum


class LabStatus(StrEnum):
    """Lifecycle state of a lab. Transitions are enforced server-side (ADR-0012)."""

    DRAFT = "draft"
    """Created but never provisioned."""

    PROVISIONING = "provisioning"
    """Containers/networks are being created."""

    RUNNING = "running"
    """All services up."""

    SLEEPING = "sleeping"
    """Containers paused — CPU freed, RAM retained (ADR-0011)."""

    STOPPING = "stopping"
    STOPPED = "stopped"
    """Containers stopped — RAM freed, volumes retained."""

    ARCHIVED = "archived"
    """Read-only; resources released, definition and snapshots kept."""

    ERROR = "error"
    """A lifecycle operation failed; see ``status_message``."""


class LabAction(StrEnum):
    """Verbs that drive :class:`LabStatus` transitions."""

    START = "start"
    STOP = "stop"
    SLEEP = "sleep"
    RESUME = "resume"
    RESTART = "restart"
    ARCHIVE = "archive"
    UNARCHIVE = "unarchive"
    SNAPSHOT = "snapshot"
    RESTORE = "restore"


class LabDifficulty(StrEnum):
    BEGINNER = "beginner"
    INTERMEDIATE = "intermediate"
    ADVANCED = "advanced"
    EXPERT = "expert"


class LabCategory(StrEnum):
    """Broad classification used for filtering and template grouping."""

    WEB = "web"
    NETWORK = "network"
    FORENSICS = "forensics"
    REVERSE_ENGINEERING = "reverse_engineering"
    CRYPTOGRAPHY = "cryptography"
    MALWARE = "malware"
    CLOUD = "cloud"
    ACTIVE_DIRECTORY = "active_directory"
    OSINT = "osint"
    BLUE_TEAM = "blue_team"
    RED_TEAM = "red_team"
    GENERAL = "general"


class LabVisibility(StrEnum):
    PRIVATE = "private"
    """Owner and users with ``lab:manage_all`` only."""

    SHARED = "shared"
    """Visible to every authenticated user."""

    PUBLIC = "public"
    """Visible to guests as well."""


class ServiceState(StrEnum):
    """Runtime state of a single container backing a lab service."""

    PENDING = "pending"
    CREATED = "created"
    RUNNING = "running"
    PAUSED = "paused"
    RESTARTING = "restarting"
    EXITED = "exited"
    DEAD = "dead"
    REMOVING = "removing"
    UNKNOWN = "unknown"


class SnapshotKind(StrEnum):
    MANUAL = "manual"
    AUTOMATIC = "automatic"
    PRE_RESTORE = "pre_restore"
    """Safety snapshot taken automatically before restoring another snapshot."""

    PRE_DESTROY = "pre_destroy"


class SnapshotStatus(StrEnum):
    PENDING = "pending"
    CREATING = "creating"
    READY = "ready"
    RESTORING = "restoring"
    FAILED = "failed"


class NetworkDriver(StrEnum):
    BRIDGE = "bridge"
    OVERLAY = "overlay"
    MACVLAN = "macvlan"
    IPVLAN = "ipvlan"
    HOST = "host"
    NONE = "none"


class NetworkScope(StrEnum):
    LOCAL = "local"
    SWARM = "swarm"
    GLOBAL = "global"


class FirewallDirection(StrEnum):
    INGRESS = "ingress"
    EGRESS = "egress"


class FirewallAction(StrEnum):
    ALLOW = "allow"
    DENY = "deny"
    LOG = "log"


class FirewallProtocol(StrEnum):
    TCP = "tcp"
    UDP = "udp"
    ICMP = "icmp"
    ANY = "any"


class StorageKind(StrEnum):
    """Logical classification of an object in the object store."""

    SNAPSHOT = "snapshot"
    EXPORT = "export"
    IMPORT = "import"
    BACKUP = "backup"
    UPLOAD = "upload"
    DOWNLOAD = "download"
    REPORT = "report"
    ARCHIVE = "archive"
    LAB_FILE = "lab_file"
    PLUGIN_PACKAGE = "plugin_package"


class ReportKind(StrEnum):
    LAB_SUMMARY = "lab_summary"
    SYSTEM_STATUS = "system_status"
    AUDIT_TRAIL = "audit_trail"
    RESOURCE_USAGE = "resource_usage"
    SNAPSHOT_INVENTORY = "snapshot_inventory"
    FULL_EXPORT = "full_export"


class ReportFormat(StrEnum):
    MARKDOWN = "markdown"
    HTML = "html"
    JSON = "json"


class ReportStatus(StrEnum):
    PENDING = "pending"
    GENERATING = "generating"
    READY = "ready"
    FAILED = "failed"


class PluginStatus(StrEnum):
    DISCOVERED = "discovered"
    """Manifest found on disk, not yet installed into the database."""

    INSTALLED = "installed"
    """Registered but not loaded (``enabled`` is false)."""

    ACTIVE = "active"
    """Loaded into the running process."""

    DISABLED = "disabled"
    ERROR = "error"
    INCOMPATIBLE = "incompatible"
    """Manifest declares an API version this build does not implement."""


class PluginCapability(StrEnum):
    """What a plugin is allowed to contribute (ADR-0013)."""

    ROUTES = "routes"
    BACKEND_MODULE = "backend_module"
    FRONTEND_PAGE = "frontend_page"
    WIDGET = "widget"
    THEME = "theme"
    LAB_TEMPLATE = "lab_template"
    AUTH_PROVIDER = "auth_provider"
    MONITORING = "monitoring"


class NotificationLevel(StrEnum):
    INFO = "info"
    SUCCESS = "success"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


class NotificationCategory(StrEnum):
    SYSTEM = "system"
    LAB = "lab"
    SECURITY = "security"
    RESOURCE = "resource"
    PLUGIN = "plugin"
    UPDATE = "update"


class AuditAction(StrEnum):
    """Canonical audit verbs. Plugins may record additional dotted verbs."""

    # auth
    AUTH_LOGIN = "auth.login"
    AUTH_LOGIN_FAILED = "auth.login_failed"
    AUTH_LOGOUT = "auth.logout"
    AUTH_REFRESH = "auth.refresh"
    AUTH_REFRESH_REUSE_DETECTED = "auth.refresh_reuse_detected"
    AUTH_PASSWORD_CHANGED = "auth.password_changed"

    # users
    USER_CREATED = "user.created"
    USER_UPDATED = "user.updated"
    USER_DELETED = "user.deleted"
    USER_ROLE_CHANGED = "user.role_changed"

    # labs
    LAB_CREATED = "lab.created"
    LAB_UPDATED = "lab.updated"
    LAB_DELETED = "lab.deleted"
    LAB_CLONED = "lab.cloned"
    LAB_STARTED = "lab.started"
    LAB_STOPPED = "lab.stopped"
    LAB_SLEPT = "lab.slept"
    LAB_RESUMED = "lab.resumed"
    LAB_ARCHIVED = "lab.archived"
    LAB_RESTORED = "lab.restored"
    LAB_EXPORTED = "lab.exported"
    LAB_IMPORTED = "lab.imported"
    LAB_SNAPSHOT_CREATED = "lab.snapshot.created"
    LAB_SNAPSHOT_RESTORED = "lab.snapshot.restored"
    LAB_SNAPSHOT_DELETED = "lab.snapshot.deleted"

    # infrastructure
    CONTAINER_STARTED = "container.started"
    CONTAINER_STOPPED = "container.stopped"
    CONTAINER_RESTARTED = "container.restarted"
    CONTAINER_REMOVED = "container.removed"
    CONTAINER_EXEC = "container.exec"
    IMAGE_BUILT = "image.built"

    # challenges / CTF
    CHALLENGE_CREATED = "challenge.created"
    CHALLENGE_PUBLISHED = "challenge.published"
    CHALLENGE_SUBMITTED = "challenge.submitted"
    CHALLENGE_HINT_UNLOCKED = "challenge.hint_unlocked"
    NETWORK_CREATED = "network.created"
    NETWORK_UPDATED = "network.updated"
    NETWORK_DELETED = "network.deleted"
    FIREWALL_RULE_CHANGED = "firewall.rule_changed"
    EXPOSURE_CREATED = "exposure.created"
    EXPOSURE_REVOKED = "exposure.revoked"

    # storage / reports
    STORAGE_UPLOADED = "storage.uploaded"
    STORAGE_DELETED = "storage.deleted"
    REPORT_GENERATED = "report.generated"

    # plugins
    PLUGIN_INSTALLED = "plugin.installed"
    PLUGIN_ENABLED = "plugin.enabled"
    PLUGIN_DISABLED = "plugin.disabled"
    PLUGIN_REMOVED = "plugin.removed"
    PLUGIN_UPDATED = "plugin.updated"

    # system
    SETTINGS_UPDATED = "system.settings_updated"


class AuditResult(StrEnum):
    SUCCESS = "success"
    FAILURE = "failure"
    DENIED = "denied"


class RestartPolicy(StrEnum):
    NO = "no"
    ON_FAILURE = "on-failure"
    ALWAYS = "always"
    UNLESS_STOPPED = "unless-stopped"


class HealthState(StrEnum):
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNHEALTHY = "unhealthy"
    UNKNOWN = "unknown"
