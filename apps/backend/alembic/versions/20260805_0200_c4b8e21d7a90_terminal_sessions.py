# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""terminal sessions

One table. It carries the **authorisation decision** as well as the session,
because no middleware runs for a WebSocket scope: every check happens when the
ticket is minted over HTTP and the row records exactly what was permitted,
including the argv (ADR-0057).

`ticket_hash` is unique so redemption is a single conditional UPDATE — a
check-then-write would let a leaked ticket be redeemed twice.

Revision ID: c4b8e21d7a90
Revises: 85433733c142
Created: 2026-08-05 02:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c4b8e21d7a90"
down_revision: str | None = "85433733c142"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "terminal_sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="pending", nullable=False),
        sa.Column("close_reason", sa.String(length=200), nullable=True),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("container_id", sa.String(length=120), nullable=False),
        sa.Column("container_name", sa.String(length=200), nullable=True),
        sa.Column("lab_id", sa.Uuid(), nullable=True),
        # Only the hash. A stored ticket is a stored credential.
        sa.Column("ticket_hash", sa.String(length=64), nullable=False),
        sa.Column("ticket_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("redeemed_at", sa.DateTime(timezone=True), nullable=True),
        # The exact argv permitted, fixed at mint time. The socket runs this and
        # nothing else — it never takes a command from the client.
        sa.Column("command", _JSON, server_default=sa.text("'[]'"), nullable=False),
        sa.Column("recording_key", sa.String(length=500), nullable=True),
        sa.Column("records_input", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("bytes_in", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("bytes_out", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("rows", sa.Integer(), server_default="24", nullable=False),
        sa.Column("cols", sa.Integer(), server_default="80", nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("context", _JSON, server_default=sa.text("'{}'"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        # SET NULL: a session record is an audit artefact and must outlive both
        # the user who opened it and the lab it ran in.
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_terminal_sessions_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["lab_id"],
            ["labs.id"],
            name=op.f("fk_terminal_sessions_lab_id_labs"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_terminal_sessions")),
        # Unique, so redemption can be one atomic conditional UPDATE.
        sa.UniqueConstraint("ticket_hash", name="uq_terminal_sessions_ticket"),
    )
    op.create_index(
        op.f("ix_terminal_sessions_created_at"), "terminal_sessions", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_terminal_sessions_status"), "terminal_sessions", ["status"], unique=False
    )
    op.create_index(
        op.f("ix_terminal_sessions_user_id"), "terminal_sessions", ["user_id"], unique=False
    )
    op.create_index(
        op.f("ix_terminal_sessions_lab_id"), "terminal_sessions", ["lab_id"], unique=False
    )
    op.create_index(
        "ix_terminal_sessions_user_created",
        "terminal_sessions",
        ["user_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_terminal_sessions_container", "terminal_sessions", ["container_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_terminal_sessions_container", table_name="terminal_sessions")
    op.drop_index("ix_terminal_sessions_user_created", table_name="terminal_sessions")
    op.drop_index(op.f("ix_terminal_sessions_lab_id"), table_name="terminal_sessions")
    op.drop_index(op.f("ix_terminal_sessions_user_id"), table_name="terminal_sessions")
    op.drop_index(op.f("ix_terminal_sessions_status"), table_name="terminal_sessions")
    op.drop_index(op.f("ix_terminal_sessions_created_at"), table_name="terminal_sessions")
    op.drop_table("terminal_sessions")
