# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Repositories for the lab domain."""

from __future__ import annotations

import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import selectinload

from app.core.pagination import Page, PageParams
from app.models.enums import LabStatus, LabVisibility
from app.models.lab import Lab, LabFavorite, LabService, LabTemplate, Snapshot, Tag, lab_tags
from app.repositories.base import BaseRepository, rowcount


class LabRepository(BaseRepository[Lab]):
    model = Lab
    searchable_fields = ("name", "slug", "description", "objective")
    sortable_fields = (
        "name",
        "slug",
        "status",
        "category",
        "difficulty",
        "created_at",
        "updated_at",
        "last_activity_at",
    )
    default_sort = "-updated_at"
    nullable_updates = (
        "description",
        "objective",
        "auto_sleep_minutes",
        "cpu_limit",
        "memory_limit_mb",
    )

    def _with_relations(self) -> Any:
        """Eager-load the relations every lab response needs.

        ``selectinload`` issues one extra query per relation rather than an
        exploding JOIN, which keeps the row count linear when a lab has many
        services and tags.
        """
        return (
            selectinload(Lab.services),
            selectinload(Lab.tags),
        )

    async def get_full(self, lab_id: uuid.UUID, *, include_deleted: bool = False) -> Lab | None:
        statement = (
            self._base_select(include_deleted=include_deleted)
            .where(Lab.id == lab_id)
            .options(*self._with_relations())
            .limit(1)
        )
        result = await self.session.execute(statement)
        return result.unique().scalar_one_or_none()

    async def get_by_slug(self, slug: str, *, include_deleted: bool = False) -> Lab | None:
        statement = (
            self._base_select(include_deleted=include_deleted)
            .where(Lab.slug == slug)
            .options(*self._with_relations())
            .limit(1)
        )
        result = await self.session.execute(statement)
        return result.unique().scalar_one_or_none()

    async def slug_exists(self, slug: str) -> bool:
        """Checks *all* rows including soft-deleted ones — slugs stay unique."""
        result = await self.session.execute(
            sa.select(sa.literal(1)).select_from(Lab).where(Lab.slug == slug).limit(1)
        )
        return result.first() is not None

    async def search(
        self,
        params: PageParams,
        *,
        viewer_id: uuid.UUID | None = None,
        can_see_all: bool = False,
        status: list[str] | None = None,
        category: list[str] | None = None,
        difficulty: list[str] | None = None,
        tags: list[str] | None = None,
        owner_id: uuid.UUID | None = None,
        favorites_only: bool = False,
        template_id: uuid.UUID | None = None,
        include_archived: bool = True,
        include_deleted: bool = False,
    ) -> Page[Lab]:
        """The single query behind the lab list, search and filter UI."""
        statement = (
            self._base_select(include_deleted=include_deleted)
            .options(*self._with_relations())
            .distinct()
        )

        # -- visibility: owner sees their own; others need SHARED/PUBLIC ------
        if not can_see_all and viewer_id is not None:
            statement = statement.where(
                sa.or_(
                    Lab.owner_id == viewer_id,
                    Lab.visibility.in_([LabVisibility.SHARED.value, LabVisibility.PUBLIC.value]),
                )
            )
        elif not can_see_all and viewer_id is None:
            statement = statement.where(Lab.visibility == LabVisibility.PUBLIC.value)

        statement = self._apply_filters(
            statement,
            {
                "status": status,
                "category": category,
                "difficulty": difficulty,
                "owner_id": owner_id,
                "template_id": template_id,
            },
        )

        if not include_archived:
            statement = statement.where(Lab.status != LabStatus.ARCHIVED.value)

        if tags:
            statement = (
                statement.join(lab_tags, lab_tags.c.lab_id == Lab.id)
                .join(Tag, Tag.id == lab_tags.c.tag_id)
                .where(Tag.name.in_(tags))
            )

        if favorites_only and viewer_id is not None:
            statement = statement.join(
                LabFavorite,
                sa.and_(LabFavorite.lab_id == Lab.id, LabFavorite.user_id == viewer_id),
            )

        return await self.paginate(params, statement=statement, include_deleted=include_deleted)

    async def count_by_status(self, *, owner_id: uuid.UUID | None = None) -> dict[str, int]:
        statement = (
            sa.select(Lab.status, sa.func.count())
            .where(Lab.deleted_at.is_(None))
            .group_by(Lab.status)
        )
        if owner_id is not None:
            statement = statement.where(Lab.owner_id == owner_id)
        result = await self.session.execute(statement)
        counts = {str(status): int(count) for status, count in result.all()}
        # Present every known status so dashboards don't need null handling.
        return {status.value: counts.get(status.value, 0) for status in LabStatus}

    async def list_by_status(self, statuses: list[str], *, limit: int = 100) -> list[Lab]:
        statement = (
            self._base_select()
            .where(Lab.status.in_(statuses))
            .options(*self._with_relations())
            .order_by(Lab.last_activity_at.desc().nullslast())
            .limit(limit)
        )
        result = await self.session.execute(statement)
        return list(result.unique().scalars().all())

    async def list_idle_candidates(self, *, idle_before: Any) -> list[Lab]:
        """Running labs eligible for auto-sleep."""
        statement = (
            self._base_select()
            .where(
                Lab.status == LabStatus.RUNNING.value,
                Lab.auto_sleep_minutes.is_not(None),
                Lab.last_activity_at.is_not(None),
                Lab.last_activity_at < idle_before,
            )
            .options(*self._with_relations())
        )
        result = await self.session.execute(statement)
        return list(result.unique().scalars().all())

    async def is_favorited(self, lab_id: uuid.UUID, user_id: uuid.UUID) -> bool:
        result = await self.session.execute(
            sa.select(sa.literal(1))
            .select_from(LabFavorite)
            .where(LabFavorite.lab_id == lab_id, LabFavorite.user_id == user_id)
            .limit(1)
        )
        return result.first() is not None

    async def favorite_ids_for(
        self, user_id: uuid.UUID, lab_ids: list[uuid.UUID]
    ) -> set[uuid.UUID]:
        """Batch favourite lookup so list rendering stays a fixed query count."""
        if not lab_ids:
            return set()
        result = await self.session.execute(
            sa.select(LabFavorite.lab_id).where(
                LabFavorite.user_id == user_id, LabFavorite.lab_id.in_(lab_ids)
            )
        )
        return set(result.scalars().all())

    async def set_favorite(self, lab_id: uuid.UUID, user_id: uuid.UUID, *, favorite: bool) -> bool:
        if favorite:
            exists = await self.is_favorited(lab_id, user_id)
            if not exists:
                self.session.add(LabFavorite(lab_id=lab_id, user_id=user_id))
                await self.session.flush()
            return True
        await self.session.execute(
            sa.delete(LabFavorite).where(
                LabFavorite.lab_id == lab_id, LabFavorite.user_id == user_id
            )
        )
        return False


class LabServiceRepository(BaseRepository[LabService]):
    model = LabService
    searchable_fields = ("name", "image")
    sortable_fields = ("name", "position", "created_at")
    default_sort = "position"

    async def list_for_lab(self, lab_id: uuid.UUID) -> list[LabService]:
        statement = (
            sa.select(LabService).where(LabService.lab_id == lab_id).order_by(LabService.position)
        )
        result = await self.session.execute(statement)
        return list(result.unique().scalars().all())

    async def get_by_container_id(self, container_id: str) -> LabService | None:
        statement = sa.select(LabService).where(LabService.container_id == container_id).limit(1)
        result = await self.session.execute(statement)
        return result.unique().scalar_one_or_none()

    async def delete_for_lab(self, lab_id: uuid.UUID) -> int:
        result = await self.session.execute(
            sa.delete(LabService).where(LabService.lab_id == lab_id)
        )
        return rowcount(result)


class LabTemplateRepository(BaseRepository[LabTemplate]):
    model = LabTemplate
    searchable_fields = ("name", "slug", "summary", "description")
    sortable_fields = ("name", "category", "difficulty", "usage_count", "created_at")
    default_sort = "name"

    async def get_by_slug(self, slug: str) -> LabTemplate | None:
        return await self.get_by(slug=slug)

    async def list_builtin(self) -> list[LabTemplate]:
        return await self.list_all(is_builtin=True)

    async def search_templates(
        self,
        params: PageParams,
        *,
        category: str | None = None,
        difficulty: str | None = None,
        tag: str | None = None,
        attack: str | None = None,
        query: str | None = None,
    ) -> Page[LabTemplate]:
        """Filtered template discovery.

        `tags` and `attack` are JSON arrays. Matching is a `LIKE` against the
        serialised array with the token *quoted* — `'%"T1190"%'` — rather than a
        dialect-specific containment operator, because the same query has to run
        on PostgreSQL and on the SQLite the test suite uses. Quoting the token
        is what makes it exact: an unquoted `LIKE '%T1190%'` would also match
        `T11901`.
        """
        statement = sa.select(LabTemplate).where(LabTemplate.deleted_at.is_(None))

        if category:
            statement = statement.where(LabTemplate.category == category)
        if difficulty:
            statement = statement.where(LabTemplate.difficulty == difficulty)
        if tag:
            token = f'%"{tag.strip().lower()}"%'
            statement = statement.where(sa.cast(LabTemplate.tags, sa.Text).like(token))
        if attack:
            token = f'%"{attack.strip().upper()}"%'
            statement = statement.where(sa.cast(LabTemplate.attack, sa.Text).like(token))
        if query:
            like = f"%{query.strip().lower()}%"
            statement = statement.where(
                sa.or_(
                    sa.func.lower(LabTemplate.name).like(like),
                    sa.func.lower(LabTemplate.slug).like(like),
                    sa.func.lower(sa.func.coalesce(LabTemplate.summary, "")).like(like),
                )
            )

        return await self.paginate(params, statement=statement)

    async def increment_usage(self, template_id: uuid.UUID) -> None:
        await self.session.execute(
            sa.update(LabTemplate)
            .where(LabTemplate.id == template_id)
            .values(usage_count=LabTemplate.usage_count + 1)
        )

    async def delete_for_plugin(self, plugin_slug: str) -> int:
        result = await self.session.execute(
            sa.delete(LabTemplate).where(LabTemplate.source_plugin == plugin_slug)
        )
        return rowcount(result)


class TagRepository(BaseRepository[Tag]):
    model = Tag
    searchable_fields = ("name", "description")
    sortable_fields = ("name", "created_at")
    default_sort = "name"

    async def get_or_create_many(self, names: list[str]) -> list[Tag]:
        """Resolve tag names to rows, creating any that don't exist yet."""
        cleaned = [name.strip().lower() for name in names if name and name.strip()]
        unique = list(dict.fromkeys(cleaned))
        if not unique:
            return []

        result = await self.session.execute(sa.select(Tag).where(Tag.name.in_(unique)))
        existing = {tag.name: tag for tag in result.unique().scalars().all()}

        created: list[Tag] = []
        for name in unique:
            if name not in existing:
                tag = Tag(name=name)
                self.session.add(tag)
                created.append(tag)
        if created:
            await self.session.flush()
        return [existing.get(name) or next(t for t in created if t.name == name) for name in unique]

    async def with_counts(self, *, limit: int = 100) -> list[tuple[Tag, int]]:
        """Tags plus how many (non-deleted) labs carry them — powers the tag cloud."""
        statement = (
            sa.select(Tag, sa.func.count(lab_tags.c.lab_id))
            .outerjoin(lab_tags, lab_tags.c.tag_id == Tag.id)
            .outerjoin(Lab, sa.and_(Lab.id == lab_tags.c.lab_id, Lab.deleted_at.is_(None)))
            .group_by(Tag.id)
            .order_by(sa.func.count(lab_tags.c.lab_id).desc(), Tag.name)
            .limit(limit)
        )
        result = await self.session.execute(statement)
        return [(tag, int(count)) for tag, count in result.all()]


class SnapshotRepository(BaseRepository[Snapshot]):
    model = Snapshot
    searchable_fields = ("name", "description")
    sortable_fields = ("name", "created_at", "size_bytes", "status")
    default_sort = "-created_at"

    async def list_for_lab(
        self, lab_id: uuid.UUID, *, include_deleted: bool = False
    ) -> list[Snapshot]:
        statement = (
            self._base_select(include_deleted=include_deleted)
            .where(Snapshot.lab_id == lab_id)
            .order_by(Snapshot.created_at.desc())
        )
        result = await self.session.execute(statement)
        return list(result.unique().scalars().all())

    async def name_exists(self, lab_id: uuid.UUID, name: str) -> bool:
        result = await self.session.execute(
            sa.select(sa.literal(1))
            .select_from(Snapshot)
            .where(Snapshot.lab_id == lab_id, Snapshot.name == name, Snapshot.deleted_at.is_(None))
            .limit(1)
        )
        return result.first() is not None

    async def total_size(self, *, lab_id: uuid.UUID | None = None) -> int:
        statement = sa.select(sa.func.coalesce(sa.func.sum(Snapshot.size_bytes), 0)).where(
            Snapshot.deleted_at.is_(None)
        )
        if lab_id is not None:
            statement = statement.where(Snapshot.lab_id == lab_id)
        result = await self.session.execute(statement)
        return int(result.scalar_one())
