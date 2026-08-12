# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Data access.

All SQL lives here. Services never build queries, and endpoints never touch the
session directly — this is what makes soft-delete scoping and permission-aware
filtering impossible to forget.
"""

from app.repositories.audit import ActivityRepository, AuditLogRepository
from app.repositories.base import BaseRepository
from app.repositories.infrastructure import (
    FirewallRuleRepository,
    NetworkRepository,
    NotificationRepository,
    PluginRepository,
    ReportRepository,
    ResourceSampleRepository,
    StorageObjectRepository,
    SystemSettingRepository,
)
from app.repositories.lab import (
    LabRepository,
    LabServiceRepository,
    LabTemplateRepository,
    SnapshotRepository,
    TagRepository,
)
from app.repositories.user import ApiKeyRepository, RefreshTokenRepository, UserRepository

__all__ = [
    "ActivityRepository",
    "ApiKeyRepository",
    "AuditLogRepository",
    "BaseRepository",
    "FirewallRuleRepository",
    "LabRepository",
    "LabServiceRepository",
    "LabTemplateRepository",
    "NetworkRepository",
    "NotificationRepository",
    "PluginRepository",
    "RefreshTokenRepository",
    "ReportRepository",
    "ResourceSampleRepository",
    "SnapshotRepository",
    "StorageObjectRepository",
    "SystemSettingRepository",
    "TagRepository",
    "UserRepository",
]
