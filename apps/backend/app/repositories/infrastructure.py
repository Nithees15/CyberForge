# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Repositories for networking, storage, plugins, reports and system tables."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

import sqlalchemy as sa

from app.db.base import utcnow
from app.models.enums import PluginStatus, StorageKind
from app.models.network import FirewallRule, Network
from app.models.notification import Notification
from app.models.plugin import Plugin
from app.models.report import Report
from app.models.storage import StorageObject
from app.models.system import ResourceSample, SystemSetting
from app.repositories.base import BaseRepository, rowcount


class NetworkRepository(BaseRepository[Network]):
    model = Network
    searchable_fields = ("name", "description", "subnet")
    sortable_fields = ("name", "driver", "created_at", "updated_at")
    default_sort = "name"
    nullable_updates = ("description", "subnet", "gateway", "ip_range")

    async def get_by_name(self, name: str, *, include_deleted: bool = False) -> Network | None:
        return await self.get_by(name=name, include_deleted=include_deleted)

    async def list_for_lab(self, lab_id: uuid.UUID) -> list[Network]:
        return await self.list_all(lab_id=lab_id)

    async def list_shared(self) -> list[Network]:
        """Networks not bound to any single lab."""
        statement = self._base_select().where(Network.lab_id.is_(None)).order_by(Network.name)
        result = await self.session.execute(statement)
        return list(result.unique().scalars().all())

    async def get_by_docker_id(self, docker_network_id: str) -> Network | None:
        return await self.get_by(docker_network_id=docker_network_id)

    async def subnet_conflicts(
        self, subnet: str, *, exclude_id: uuid.UUID | None = None
    ) -> Network | None:
        """Exact-CIDR conflict check.

        Overlap detection for differing prefixes is done in the service layer
        with :mod:`ipaddress`; doing it in SQL would require PostgreSQL's
        ``inet`` operators and break SQLite portability (ADR-0003).
        """
        statement = self._base_select().where(Network.subnet == subnet)
        if exclude_id is not None:
            statement = statement.where(Network.id != exclude_id)
        result = await self.session.execute(statement.limit(1))
        return result.unique().scalar_one_or_none()

    async def all_subnets(
        self, *, exclude_id: uuid.UUID | None = None
    ) -> list[tuple[uuid.UUID, str]]:
        statement = sa.select(Network.id, Network.subnet).where(
            Network.deleted_at.is_(None), Network.subnet.is_not(None)
        )
        if exclude_id is not None:
            statement = statement.where(Network.id != exclude_id)
        result = await self.session.execute(statement)
        return [(row[0], row[1]) for row in result.all()]


class FirewallRuleRepository(BaseRepository[FirewallRule]):
    model = FirewallRule
    searchable_fields = ("name", "description")
    sortable_fields = ("priority", "name", "created_at")
    default_sort = "priority"

    async def list_for_network(self, network_id: uuid.UUID) -> list[FirewallRule]:
        statement = (
            sa.select(FirewallRule)
            .where(FirewallRule.network_id == network_id)
            .order_by(FirewallRule.priority, FirewallRule.created_at)
        )
        result = await self.session.execute(statement)
        return list(result.unique().scalars().all())

    async def next_priority(self, network_id: uuid.UUID) -> int:
        statement = sa.select(sa.func.coalesce(sa.func.max(FirewallRule.priority), 0)).where(
            FirewallRule.network_id == network_id
        )
        result = await self.session.execute(statement)
        return int(result.scalar_one()) + 10


class StorageObjectRepository(BaseRepository[StorageObject]):
    model = StorageObject
    searchable_fields = ("filename", "object_key")
    sortable_fields = ("filename", "size_bytes", "created_at", "kind")
    default_sort = "-created_at"

    async def get_by_key(
        self, object_key: str, *, include_deleted: bool = False
    ) -> StorageObject | None:
        return await self.get_by(object_key=object_key, include_deleted=include_deleted)

    async def usage_by_kind(self) -> dict[str, dict[str, int]]:
        """Object count and total bytes per classification — powers the storage page."""
        statement = (
            sa.select(
                StorageObject.kind,
                sa.func.count(),
                sa.func.coalesce(sa.func.sum(StorageObject.size_bytes), 0),
            )
            .where(StorageObject.deleted_at.is_(None))
            .group_by(StorageObject.kind)
        )
        result = await self.session.execute(statement)
        usage = {
            kind: {"count": int(count), "bytes": int(total)} for kind, count, total in result.all()
        }
        return {kind.value: usage.get(kind.value, {"count": 0, "bytes": 0}) for kind in StorageKind}

    async def total_bytes(self, *, owner_id: uuid.UUID | None = None) -> int:
        statement = sa.select(sa.func.coalesce(sa.func.sum(StorageObject.size_bytes), 0)).where(
            StorageObject.deleted_at.is_(None)
        )
        if owner_id is not None:
            statement = statement.where(StorageObject.owner_id == owner_id)
        result = await self.session.execute(statement)
        return int(result.scalar_one())

    async def list_expired(self, *, limit: int = 500) -> list[StorageObject]:
        statement = (
            self._base_select()
            .where(StorageObject.expires_at.is_not(None), StorageObject.expires_at < utcnow())
            .limit(limit)
        )
        result = await self.session.execute(statement)
        return list(result.unique().scalars().all())


class PluginRepository(BaseRepository[Plugin]):
    model = Plugin
    searchable_fields = ("name", "slug", "description", "author")
    sortable_fields = ("name", "slug", "version", "status", "created_at")
    default_sort = "name"

    async def get_by_slug(self, slug: str, *, include_deleted: bool = False) -> Plugin | None:
        return await self.get_by(slug=slug, include_deleted=include_deleted)

    async def list_enabled(self) -> list[Plugin]:
        statement = self._base_select().where(Plugin.enabled.is_(True)).order_by(Plugin.slug)
        result = await self.session.execute(statement)
        return list(result.unique().scalars().all())

    async def count_by_status(self) -> dict[str, int]:
        statement = (
            sa.select(Plugin.status, sa.func.count())
            .where(Plugin.deleted_at.is_(None))
            .group_by(Plugin.status)
        )
        result = await self.session.execute(statement)
        counts = {str(status): int(count) for status, count in result.all()}
        return {status.value: counts.get(status.value, 0) for status in PluginStatus}


class ReportRepository(BaseRepository[Report]):
    model = Report
    searchable_fields = ("title",)
    sortable_fields = ("title", "kind", "format", "created_at", "size_bytes")
    default_sort = "-created_at"

    async def list_for_lab(self, lab_id: uuid.UUID) -> list[Report]:
        return await self.list_all(lab_id=lab_id)

    async def count_by_kind(self) -> dict[str, int]:
        statement = (
            sa.select(Report.kind, sa.func.count())
            .where(Report.deleted_at.is_(None))
            .group_by(Report.kind)
        )
        result = await self.session.execute(statement)
        return {kind: int(count) for kind, count in result.all()}


class NotificationRepository(BaseRepository[Notification]):
    model = Notification
    searchable_fields = ("title", "body")
    sortable_fields = ("created_at", "level")
    default_sort = "-created_at"

    def _visible_to(self, user_id: uuid.UUID) -> Any:
        """User-targeted notifications plus broadcasts."""
        return sa.or_(Notification.user_id == user_id, Notification.user_id.is_(None))

    async def list_for_user(
        self, user_id: uuid.UUID, *, unread_only: bool = False, limit: int = 50
    ) -> list[Notification]:
        statement = sa.select(Notification).where(self._visible_to(user_id))
        if unread_only:
            statement = statement.where(Notification.read_at.is_(None))
        statement = statement.order_by(Notification.created_at.desc()).limit(limit)
        result = await self.session.execute(statement)
        return list(result.unique().scalars().all())

    async def unread_count(self, user_id: uuid.UUID) -> int:
        statement = (
            sa.select(sa.func.count())
            .select_from(Notification)
            .where(self._visible_to(user_id), Notification.read_at.is_(None))
        )
        result = await self.session.execute(statement)
        return int(result.scalar_one())

    async def mark_all_read(self, user_id: uuid.UUID) -> int:
        result = await self.session.execute(
            sa.update(Notification)
            .where(Notification.user_id == user_id, Notification.read_at.is_(None))
            .values(read_at=utcnow())
        )
        return rowcount(result)

    async def find_duplicate(
        self, dedupe_key: str, *, within_minutes: int = 60
    ) -> Notification | None:
        """Look for a recent identical notification so repeats can be collapsed."""
        cutoff = utcnow() - timedelta(minutes=within_minutes)
        statement = (
            sa.select(Notification)
            .where(Notification.dedupe_key == dedupe_key, Notification.created_at >= cutoff)
            .order_by(Notification.created_at.desc())
            .limit(1)
        )
        result = await self.session.execute(statement)
        return result.unique().scalar_one_or_none()

    async def purge_older_than(self, days: int) -> int:
        cutoff = utcnow() - timedelta(days=days)
        result = await self.session.execute(
            sa.delete(Notification).where(
                Notification.created_at < cutoff, Notification.read_at.is_not(None)
            )
        )
        return rowcount(result)


class SystemSettingRepository(BaseRepository[SystemSetting]):
    model = SystemSetting
    searchable_fields = ("key", "description")
    sortable_fields = ("key", "category", "updated_at")
    default_sort = "key"

    async def get_value(self, key: str, default: Any = None) -> Any:
        result = await self.session.execute(
            sa.select(SystemSetting.value).where(SystemSetting.key == key).limit(1)
        )
        row = result.scalar_one_or_none()
        return row if row is not None else default

    async def set_value(
        self,
        key: str,
        value: dict[str, Any],
        *,
        description: str | None = None,
        category: str = "general",
        is_public: bool = False,
        updated_by_id: uuid.UUID | None = None,
    ) -> SystemSetting:
        existing = await self.session.get(SystemSetting, key)
        if existing is None:
            existing = SystemSetting(
                key=key,
                value=value,
                description=description,
                category=category,
                is_public=is_public,
                updated_by_id=updated_by_id,
            )
            self.session.add(existing)
        else:
            existing.value = value
            existing.updated_by_id = updated_by_id
            if description is not None:
                existing.description = description
        await self.session.flush()
        return existing

    async def list_by_category(
        self, category: str | None = None, *, public_only: bool = False
    ) -> list[SystemSetting]:
        statement = sa.select(SystemSetting)
        if category:
            statement = statement.where(SystemSetting.category == category)
        if public_only:
            statement = statement.where(SystemSetting.is_public.is_(True))
        result = await self.session.execute(
            statement.order_by(SystemSetting.category, SystemSetting.key)
        )
        return list(result.unique().scalars().all())


class ResourceSampleRepository(BaseRepository[ResourceSample]):
    model = ResourceSample
    sortable_fields = ("captured_at",)
    default_sort = "-captured_at"

    async def recent(self, *, hours: int = 6, limit: int = 720) -> list[ResourceSample]:
        cutoff = utcnow() - timedelta(hours=hours)
        statement = (
            sa.select(ResourceSample)
            .where(ResourceSample.captured_at >= cutoff)
            .order_by(ResourceSample.captured_at.asc())
            .limit(limit)
        )
        result = await self.session.execute(statement)
        return list(result.unique().scalars().all())

    async def purge_older_than(self, *, hours: int) -> int:
        cutoff: datetime = utcnow() - timedelta(hours=hours)
        result = await self.session.execute(
            sa.delete(ResourceSample).where(ResourceSample.captured_at < cutoff)
        )
        return rowcount(result)
