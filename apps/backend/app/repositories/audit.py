# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Repositories for the audit trail and activity feed."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

import sqlalchemy as sa

from app.core.pagination import Page, PageParams
from app.db.base import utcnow
from app.models.audit import Activity, AuditLog
from app.repositories.base import BaseRepository, rowcount


class AuditLogRepository(BaseRepository[AuditLog]):
    """Append-only. There is deliberately no ``update`` or ``delete`` path
    exposed through the API (ADR-0016)."""

    model = AuditLog
    searchable_fields = ("action", "actor_username", "resource_label", "message")
    sortable_fields = ("created_at", "action", "actor_username", "result")
    default_sort = "-created_at"

    async def search(
        self,
        params: PageParams,
        *,
        actor_id: uuid.UUID | None = None,
        action: str | None = None,
        action_prefix: str | None = None,
        resource_type: str | None = None,
        resource_id: str | None = None,
        result: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> Page[AuditLog]:
        statement = sa.select(AuditLog)
        statement = self._apply_filters(
            statement,
            {
                "actor_id": actor_id,
                "action": action,
                "resource_type": resource_type,
                "resource_id": resource_id,
                "result": result,
            },
        )
        if action_prefix:
            statement = statement.where(AuditLog.action.startswith(action_prefix))
        if since is not None:
            statement = statement.where(AuditLog.created_at >= since)
        if until is not None:
            statement = statement.where(AuditLog.created_at <= until)
        return await self.paginate(params, statement=statement)

    async def recent_for_resource(
        self, resource_type: str, resource_id: str, *, limit: int = 20
    ) -> list[AuditLog]:
        statement = (
            sa.select(AuditLog)
            .where(
                AuditLog.resource_type == resource_type, AuditLog.resource_id == str(resource_id)
            )
            .order_by(AuditLog.created_at.desc())
            .limit(limit)
        )
        result = await self.session.execute(statement)
        return list(result.unique().scalars().all())

    async def count_since(self, since: datetime, *, result: str | None = None) -> int:
        statement = (
            sa.select(sa.func.count()).select_from(AuditLog).where(AuditLog.created_at >= since)
        )
        if result is not None:
            statement = statement.where(AuditLog.result == result)
        query_result = await self.session.execute(statement)
        return int(query_result.scalar_one())

    async def top_actions(self, *, since: datetime, limit: int = 10) -> list[tuple[str, int]]:
        statement = (
            sa.select(AuditLog.action, sa.func.count())
            .where(AuditLog.created_at >= since)
            .group_by(AuditLog.action)
            .order_by(sa.func.count().desc())
            .limit(limit)
        )
        result = await self.session.execute(statement)
        return [(action, int(count)) for action, count in result.all()]


class ActivityRepository(BaseRepository[Activity]):
    model = Activity
    searchable_fields = ("summary", "verb", "object_label", "actor_label")
    sortable_fields = ("created_at", "verb")
    default_sort = "-created_at"

    async def feed(self, *, limit: int = 20, actor_id: uuid.UUID | None = None) -> list[Activity]:
        statement = sa.select(Activity)
        if actor_id is not None:
            statement = statement.where(Activity.actor_id == actor_id)
        statement = statement.order_by(Activity.created_at.desc()).limit(limit)
        result = await self.session.execute(statement)
        return list(result.unique().scalars().all())

    async def for_object(
        self, object_type: str, object_id: str, *, limit: int = 20
    ) -> list[Activity]:
        statement = (
            sa.select(Activity)
            .where(Activity.object_type == object_type, Activity.object_id == str(object_id))
            .order_by(Activity.created_at.desc())
            .limit(limit)
        )
        result = await self.session.execute(statement)
        return list(result.unique().scalars().all())

    async def purge_older_than(self, days: int) -> int:
        cutoff = utcnow() - timedelta(days=days)
        result = await self.session.execute(sa.delete(Activity).where(Activity.created_at < cutoff))
        return rowcount(result)
