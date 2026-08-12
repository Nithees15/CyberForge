# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Generic repository.

The repository layer owns *how data is fetched*; services own *what it means*.
Endpoints never build queries. This keeps SQL in one place, makes soft-delete
scoping impossible to forget, and lets services be unit-tested against fakes
that satisfy the same protocol.

Every method that reads a soft-deletable model excludes deleted rows unless
``include_deleted=True`` is passed explicitly.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any, Generic, TypeVar, cast

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute
from sqlalchemy.sql import Select

from app.core.metrics import record_db_query
from app.core.pagination import Page, PageParams, SortField
from app.db.base import Base, SoftDeleteMixin, utcnow

ModelT = TypeVar("ModelT", bound=Base)


def rowcount(result: Any) -> int:
    """Rows affected by an UPDATE or DELETE.

    ``AsyncSession.execute`` is typed as returning ``Result``, which has no
    ``rowcount``; the concrete object returned for a DML statement is a
    ``CursorResult``, which does. This helper keeps the narrowing in one place
    instead of a cast at every call site.
    """
    return int(getattr(result, "rowcount", 0) or 0)


class BaseRepository(Generic[ModelT]):
    """CRUD + pagination for a single model.

    Subclasses set :attr:`model` and, optionally, :attr:`searchable_fields` and
    :attr:`default_sort`.
    """

    model: type[ModelT]

    #: Columns scanned by the ``q=`` free-text filter.
    searchable_fields: tuple[str, ...] = ()

    #: Applied when the caller supplies no ``sort`` expression.
    default_sort: str = "-created_at"

    #: Columns a caller is permitted to sort by.
    sortable_fields: tuple[str, ...] = ("created_at", "updated_at")

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # ------------------------------------------------------------- internals
    @property
    def _name(self) -> str:
        return type(self).__name__

    @property
    def _supports_soft_delete(self) -> bool:
        return issubclass(self.model, SoftDeleteMixin)

    def _column(self, name: str) -> InstrumentedAttribute[Any]:
        column = getattr(self.model, name, None)
        if column is None:
            raise AttributeError(f"{self.model.__name__} has no attribute '{name}'")
        return cast("InstrumentedAttribute[Any]", column)

    def _base_select(self, *, include_deleted: bool = False) -> Select[tuple[ModelT]]:
        statement: Select[tuple[ModelT]] = sa.select(self.model)
        if self._supports_soft_delete and not include_deleted:
            statement = statement.where(self.model.deleted_at.is_(None))  # type: ignore[attr-defined]
        return statement

    def _apply_search(self, statement: Select[Any], term: str | None) -> Select[Any]:
        if not term or not self.searchable_fields:
            return statement
        # ILIKE on PostgreSQL; SQLAlchemy emits lower(...) LIKE lower(...) on
        # SQLite, so behaviour is consistent across both dialects.
        pattern = f"%{term}%"
        clauses = [self._column(field).ilike(pattern) for field in self.searchable_fields]
        return statement.where(sa.or_(*clauses))

    def _apply_sort(self, statement: Select[Any], fields: Sequence[SortField]) -> Select[Any]:
        if not fields:
            return statement
        order_by = [
            self._column(field.column).desc()
            if field.descending
            else self._column(field.column).asc()
            for field in fields
        ]
        return statement.order_by(*order_by)

    def _apply_filters(self, statement: Select[Any], filters: dict[str, Any]) -> Select[Any]:
        """Apply simple equality / IN / NULL filters.

        ``None`` values are skipped so callers can pass optional query
        parameters straight through.
        """
        for field, value in filters.items():
            if value is None:
                continue
            column = self._column(field)
            if isinstance(value, (list, tuple, set)):
                values = list(value)
                if not values:
                    continue
                statement = statement.where(column.in_(values))
            else:
                statement = statement.where(column == value)
        return statement

    async def _count(self, statement: Select[Any]) -> int:
        subquery = statement.order_by(None).options().subquery()
        result = await self.session.execute(sa.select(sa.func.count()).select_from(subquery))
        return int(result.scalar_one())

    # ------------------------------------------------------------------ reads
    async def get(
        self, entity_id: uuid.UUID | str, *, include_deleted: bool = False
    ) -> ModelT | None:
        record_db_query(self._name, "get")
        statement = self._base_select(include_deleted=include_deleted).where(
            self._column("id") == entity_id
        )
        result = await self.session.execute(statement.limit(1))
        return result.unique().scalar_one_or_none()

    async def get_by(self, *, include_deleted: bool = False, **filters: Any) -> ModelT | None:
        record_db_query(self._name, "get_by")
        statement = self._apply_filters(
            self._base_select(include_deleted=include_deleted), filters
        ).limit(1)
        result = await self.session.execute(statement)
        return result.unique().scalar_one_or_none()

    async def exists(self, **filters: Any) -> bool:
        statement = self._apply_filters(self._base_select(), filters).limit(1)
        result = await self.session.execute(
            sa.select(sa.literal(1)).select_from(statement.subquery())
        )
        return result.first() is not None

    async def list_all(
        self,
        *,
        include_deleted: bool = False,
        limit: int | None = None,
        **filters: Any,
    ) -> list[ModelT]:
        record_db_query(self._name, "list")
        statement = self._apply_filters(self._base_select(include_deleted=include_deleted), filters)
        statement = self._apply_sort(
            statement, PageParams().parse_sort(self.sortable_fields, self.default_sort)
        )
        if limit:
            statement = statement.limit(limit)
        result = await self.session.execute(statement)
        return list(result.unique().scalars().all())

    async def count(self, *, include_deleted: bool = False, **filters: Any) -> int:
        statement = self._apply_filters(self._base_select(include_deleted=include_deleted), filters)
        return await self._count(statement)

    async def paginate(
        self,
        params: PageParams,
        *,
        statement: Select[Any] | None = None,
        include_deleted: bool = False,
        **filters: Any,
    ) -> Page[ModelT]:
        """Return one page plus the total count.

        Two queries are issued (count + page). That is the correct trade-off
        here: window-function counting would make every page load pay for the
        full scan even when the caller only renders the first page.
        """
        record_db_query(self._name, "paginate")
        base = (
            statement
            if statement is not None
            else self._base_select(include_deleted=include_deleted)
        )
        base = self._apply_filters(base, filters)
        base = self._apply_search(base, params.q)

        # Parse (and therefore validate) the sort expression *before* issuing any
        # query, so an invalid field is rejected consistently rather than only
        # when the result set happens to be non-empty.
        sort_fields = params.parse_sort(self.sortable_fields, self.default_sort)

        total = await self._count(base)
        if total == 0:
            return Page.empty(params)

        page_statement = (
            self._apply_sort(base, sort_fields).offset(params.offset).limit(params.limit)
        )
        result = await self.session.execute(page_statement)
        items = list(result.unique().scalars().all())
        return Page(items=items, total=total, page=params.page, page_size=params.page_size)

    # ----------------------------------------------------------------- writes
    async def create(self, **values: Any) -> ModelT:
        record_db_query(self._name, "create")
        instance = self.model(**values)
        self.session.add(instance)
        await self.session.flush()
        await self.session.refresh(instance)
        return instance

    def add(self, instance: ModelT) -> ModelT:
        """Stage an already-constructed instance without flushing."""
        self.session.add(instance)
        return instance

    async def update(self, instance: ModelT, **values: Any) -> ModelT:
        record_db_query(self._name, "update")
        for field, value in values.items():
            if value is not None or field in getattr(self, "nullable_updates", ()):
                setattr(instance, field, value)
        await self.session.flush()
        return instance

    async def delete(self, instance: ModelT, *, hard: bool = False) -> None:
        """Soft-delete when the model supports it, unless ``hard=True``."""
        record_db_query(self._name, "delete")
        if self._supports_soft_delete and not hard:
            instance.deleted_at = utcnow()  # type: ignore[attr-defined]
            await self.session.flush()
            return
        await self.session.delete(instance)
        await self.session.flush()

    async def restore(self, instance: ModelT) -> ModelT:
        if not self._supports_soft_delete:
            raise TypeError(f"{self.model.__name__} does not support soft delete")
        instance.deleted_at = None  # type: ignore[attr-defined]
        await self.session.flush()
        return instance

    async def bulk_create(self, rows: Sequence[dict[str, Any]]) -> list[ModelT]:
        if not rows:
            return []
        record_db_query(self._name, "bulk_create")
        instances = [self.model(**row) for row in rows]
        self.session.add_all(instances)
        await self.session.flush()
        return instances

    async def flush(self) -> None:
        await self.session.flush()
