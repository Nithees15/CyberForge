# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Saved requests and the payload library for the HTTP workbench.

The workbench is the answer to the question that started all of this — "how do I
access the player service" — which turned out to mean "how do I poke the target",
not "give me a shell" (ADR-0064).
"""

from __future__ import annotations

import uuid

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import (
    Base,
    JSONVariant,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
)


class SavedRequest(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """A named request a user wants to keep and replay."""

    __tablename__ = "saved_requests"
    __table_args__ = (sa.Index("ix_saved_requests_owner_lab", "owner_id", "lab_id"),)

    name: Mapped[str] = mapped_column(sa.String(200), nullable=False)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    #: Scoped to a lab so a request against one exercise does not clutter another.
    lab_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("labs.id", ondelete="CASCADE"), nullable=True
    )

    service_name: Mapped[str] = mapped_column(sa.String(120), nullable=False)
    method: Mapped[str] = mapped_column(
        sa.String(10), nullable=False, default="GET", server_default="GET"
    )
    port: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=80, server_default="80")
    path: Mapped[str] = mapped_column(
        sa.String(2000), nullable=False, default="/", server_default="/"
    )
    headers: Mapped[dict[str, str]] = mapped_column(
        JSONVariant, nullable=False, default=dict, server_default=sa.text("'{}'")
    )
    body: Mapped[str | None] = mapped_column(sa.Text, nullable=True)


class PayloadLibraryEntry(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """A seeded, editable payload — SQLi, XSS, traversal and so on.

    Seeded on first boot and editable afterwards, so a user can extend the
    library without a code change and a fresh install still arrives with the
    common cases already present.
    """

    __tablename__ = "payload_library"

    #: `index=True` here creates `ix_payload_library_category`; a second explicit
    #: Index of the same name makes `create_all` fail.
    category: Mapped[str] = mapped_column(sa.String(48), nullable=False, index=True)
    name: Mapped[str] = mapped_column(sa.String(200), nullable=False)
    payload: Mapped[str] = mapped_column(sa.Text, nullable=False)
    description: Mapped[str | None] = mapped_column(sa.String(500), nullable=True)
    #: True for the shipped set, so a reseed can refresh them without clobbering
    #: a user's own additions.
    is_builtin: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, default=False, server_default=sa.false()
    )
