# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""SQLAlchemy models.

Importing this package registers every model on ``Base.metadata``, which is what
Alembic autogenerate and ``create_all`` rely on. Import it — not the individual
modules — anywhere the full metadata is required.
"""

from app.db.base import Base
from app.models.audit import Activity, AuditLog
from app.models.challenge import (
    Challenge,
    ChallengeInstance,
    CtfEvent,
    Hint,
    HintUnlock,
    Submission,
)
from app.models.engagement import (
    Engagement,
    Evidence,
    Finding,
    FindingTemplate,
    Target,
)
from app.models.enums import (
    AuditAction,
    AuditResult,
    FirewallAction,
    FirewallDirection,
    FirewallProtocol,
    HealthState,
    LabAction,
    LabCategory,
    LabDifficulty,
    LabStatus,
    LabVisibility,
    NetworkDriver,
    NetworkScope,
    NotificationCategory,
    NotificationLevel,
    PluginCapability,
    PluginStatus,
    ReportFormat,
    ReportKind,
    ReportStatus,
    RestartPolicy,
    ServiceState,
    SnapshotKind,
    SnapshotStatus,
    StorageKind,
)
from app.models.exposure import Exposure
from app.models.identity import (
    CustomRole,
    IdentityProvider,
    MfaMethod,
    RecoveryCode,
    Team,
    TeamMember,
    UserRoleAssignment,
)
from app.models.lab import Lab, LabFavorite, LabService, LabTemplate, Snapshot, Tag, lab_tags
from app.models.network import FirewallRule, Network
from app.models.notification import Notification
from app.models.ops import ImageBuild, ImageScan, Job, Webhook, WebhookDelivery
from app.models.plugin import Plugin
from app.models.report import Report
from app.models.storage import StorageObject
from app.models.system import ResourceSample, SystemSetting
from app.models.terminal import TerminalSession
from app.models.user import ApiKey, RefreshToken, User
from app.models.workbench import PayloadLibraryEntry, SavedRequest

__all__ = [
    "Activity",
    "ApiKey",
    "AuditAction",
    "AuditLog",
    "AuditResult",
    "Base",
    "Challenge",
    "ChallengeInstance",
    "CtfEvent",
    "CustomRole",
    "Engagement",
    "Evidence",
    "Exposure",
    "Finding",
    "FindingTemplate",
    "FirewallAction",
    "FirewallDirection",
    "FirewallProtocol",
    "FirewallRule",
    "HealthState",
    "Hint",
    "HintUnlock",
    "IdentityProvider",
    "ImageBuild",
    "ImageScan",
    "Job",
    "Lab",
    "LabAction",
    "LabCategory",
    "LabDifficulty",
    "LabFavorite",
    "LabService",
    "LabStatus",
    "LabTemplate",
    "LabVisibility",
    "MfaMethod",
    "Network",
    "NetworkDriver",
    "NetworkScope",
    "Notification",
    "NotificationCategory",
    "NotificationLevel",
    "PayloadLibraryEntry",
    "Plugin",
    "PluginCapability",
    "PluginStatus",
    "RecoveryCode",
    "RefreshToken",
    "Report",
    "ReportFormat",
    "ReportKind",
    "ReportStatus",
    "ResourceSample",
    "RestartPolicy",
    "SavedRequest",
    "ServiceState",
    "Snapshot",
    "SnapshotKind",
    "SnapshotStatus",
    "StorageKind",
    "StorageObject",
    "Submission",
    "SystemSetting",
    "Tag",
    "Target",
    "Team",
    "TeamMember",
    "TerminalSession",
    "User",
    "UserRoleAssignment",
    "Webhook",
    "WebhookDelivery",
    "lab_tags",
]
