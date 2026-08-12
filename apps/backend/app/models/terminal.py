# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Interactive terminal sessions.

A pty stream that is not persisted cannot be replayed, attached to, or audited
after the fact — so the session row and the recording are one feature, not two
(ADR-0056).

The row also carries the **authorisation decision**. A WebSocket handshake runs
under no middleware: no rate limiter, no CSRF, no request-context binding, no
permission dependency. So every check happens when the ticket is *minted* over
ordinary HTTP, and the row records exactly what was permitted. Redemption is one
atomic conditional UPDATE — the ticket is single-use and cannot be replayed.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import (
    Base,
    JSONVariant,
    TimestampMixin,
    TimestampTZ,
    UUIDPrimaryKeyMixin,
)


class TerminalSession(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """One interactive shell, from mint to close."""

    __tablename__ = "terminal_sessions"
    __table_args__ = (
        # The redemption lookup, which happens on every WebSocket open.
        sa.UniqueConstraint("ticket_hash", name="uq_terminal_sessions_ticket"),
        sa.Index("ix_terminal_sessions_user_created", "user_id", "created_at"),
        sa.Index("ix_terminal_sessions_container", "container_id"),
    )

    #: pending | active | closed | expired | failed
    status: Mapped[str] = mapped_column(
        sa.String(16), nullable=False, default="pending", server_default="pending", index=True
    )
    close_reason: Mapped[str | None] = mapped_column(sa.String(200), nullable=True)

    user_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    container_id: Mapped[str] = mapped_column(sa.String(120), nullable=False)
    container_name: Mapped[str | None] = mapped_column(sa.String(200), nullable=True)
    lab_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("labs.id", ondelete="SET NULL"), nullable=True, index=True
    )

    #: SHA-256 of the single-use ticket. The plaintext is returned once, at mint,
    #: and never stored — a stored ticket is a stored credential.
    ticket_hash: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    #: Tickets are short-lived on purpose: the window between minting and opening
    #: the socket is a page transition, not a session.
    ticket_expires_at: Mapped[datetime] = mapped_column(TimestampTZ, nullable=False)
    #: Set on redemption, which is what makes the ticket single-use.
    redeemed_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)

    #: The exact argv permitted, decided at mint time under the full middleware
    #: stack. The socket handler runs this and nothing else — it never takes a
    #: command from the client, because there is no permission check there.
    command: Mapped[list[str]] = mapped_column(
        JSONVariant, nullable=False, default=list, server_default=sa.text("'[]'")
    )

    #: Recording, as an asciicast v2 storage object. Null when not recorded.
    recording_key: Mapped[str | None] = mapped_column(sa.String(500), nullable=True)
    #: Output only by default. Input recording captures passwords typed into
    #: `su`, `ssh` and `mysql`, so it is opt-in with a warning (ADR-0058).
    records_input: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, default=False, server_default=sa.false()
    )

    bytes_in: Mapped[int] = mapped_column(
        sa.BigInteger, nullable=False, default=0, server_default="0"
    )
    bytes_out: Mapped[int] = mapped_column(
        sa.BigInteger, nullable=False, default=0, server_default="0"
    )
    rows: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=24, server_default="24")
    cols: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=80, server_default="80")

    started_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)

    #: Request context captured at mint, since the socket has none.
    context: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict, server_default=sa.text("'{}'")
    )

    @property
    def is_replayable(self) -> bool:
        return self.recording_key is not None and self.status in {"closed", "failed"}
