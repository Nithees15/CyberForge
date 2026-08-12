# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Declarative base, naming conventions, portable column types and model mixins.

Portability note (ADR-0003): no PostgreSQL-only type appears in a model
definition. ``JSONB`` is applied as a *variant* of ``JSON`` so PostgreSQL gets
JSONB and SQLite gets JSON, which lets the whole test suite run in-memory.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, ClassVar

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, declared_attr, mapped_column

# Deterministic constraint names. Without these, Alembic autogenerate cannot
# reliably emit DROP CONSTRAINT for unnamed constraints, and SQLite batch-mode
# migrations fail outright.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_N_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

#: JSON column that becomes JSONB on PostgreSQL and plain JSON elsewhere.
JSONVariant = sa.JSON().with_variant(JSONB, "postgresql")


class UtcDateTime(sa.types.TypeDecorator[datetime]):
    """Timestamp that is always timezone-aware UTC, on every dialect.

    PostgreSQL's ``TIMESTAMPTZ`` round-trips an aware datetime correctly, but
    SQLite has no timezone concept and hands back a *naive* value. Mixing the
    two produces ``TypeError: can't compare offset-naive and offset-aware
    datetimes`` at the point of comparison — far from the cause.

    Since every value in this schema is UTC by convention, normalising on the
    way in and attaching UTC on the way out is both correct and dialect-neutral.
    It is what makes the portable-testing decision in ADR-0003 actually hold.
    """

    impl = sa.DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: object) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            # A naive value reaching the database is a bug upstream; assume UTC
            # rather than silently applying the server's local zone.
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    def process_result_value(self, value: datetime | None, dialect: object) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


#: Timezone-aware timestamp. Values are always stored and returned in UTC.
TimestampTZ = UtcDateTime()


def utcnow() -> datetime:
    """Timezone-aware UTC now. Used as the Python-side default everywhere."""
    return datetime.now(UTC)


class Base(DeclarativeBase):
    """Declarative base for every CyberForge model."""

    metadata = sa.MetaData(naming_convention=NAMING_CONVENTION)

    type_annotation_map: ClassVar[dict[Any, Any]] = {
        dict[str, Any]: JSONVariant,
        list[str]: JSONVariant,
        list[dict[str, Any]]: JSONVariant,
        datetime: UtcDateTime(),
        uuid.UUID: sa.Uuid(as_uuid=True),
    }

    def to_dict(self, *, exclude: set[str] | None = None) -> dict[str, Any]:
        """Shallow column dump. Relationships are not traversed."""
        skip = exclude or set()
        return {
            column.key: getattr(self, column.key)
            for column in sa.inspect(self).mapper.column_attrs
            if column.key not in skip
        }

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        identifier = getattr(self, "id", None)
        return f"<{type(self).__name__} id={identifier}>"


class UUIDPrimaryKeyMixin:
    """UUID v4 primary key.

    UUIDs are used rather than sequential integers so that identifiers can be
    generated client-side, exported/imported across installations without
    collision, and do not leak row counts.
    """

    id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        sort_order=-100,
    )


class TimestampMixin:
    """``created_at`` / ``updated_at`` audit timestamps."""

    created_at: Mapped[datetime] = mapped_column(
        TimestampTZ,
        nullable=False,
        default=utcnow,
        server_default=sa.func.now(),
        index=True,
        sort_order=100,
    )
    updated_at: Mapped[datetime] = mapped_column(
        TimestampTZ,
        nullable=False,
        default=utcnow,
        onupdate=utcnow,
        server_default=sa.func.now(),
        sort_order=101,
    )


class SoftDeleteMixin:
    """Recoverable deletion via a ``deleted_at`` marker (ADR-0016).

    Repositories filter ``deleted_at IS NULL`` by default; passing
    ``include_deleted=True`` requires an elevated permission at the API layer.
    """

    deleted_at: Mapped[datetime | None] = mapped_column(
        TimestampTZ, nullable=True, index=True, default=None, sort_order=102
    )

    @property
    def is_deleted(self) -> bool:
        return self.deleted_at is not None

    def soft_delete(self, *, at: datetime | None = None) -> None:
        self.deleted_at = at or utcnow()

    def restore(self) -> None:
        self.deleted_at = None


class SlugMixin:
    """Human-readable, URL-safe unique identifier."""

    @declared_attr
    @classmethod
    def slug(cls) -> Mapped[str]:
        return mapped_column(sa.String(160), nullable=False, unique=True, index=True)


class MetadataMixin:
    """Free-form JSON bag for extensions and plugin-owned data.

    The attribute is named ``extra`` because ``metadata`` is reserved by
    SQLAlchemy's declarative machinery.
    """

    extra: Mapped[dict[str, Any]] = mapped_column(
        "extra", JSONVariant, nullable=False, default=dict, server_default=sa.text("'{}'")
    )


class AuditedMixin(TimestampMixin, SoftDeleteMixin):
    """Timestamps + soft delete, the common combination for user-owned records."""
