# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""exposures and workbench

Three tables for Phase 7. `exposures` records a time-boxed, audited hole in the
isolation default (ADR-0063); `saved_requests` and `payload_library` back the
HTTP workbench (ADR-0064). None carries a secret — the workbench never persists
a response, only the request template.

Revision ID: fe2ee7e7ef73
Revises: b48bb9bf94bd
Created: 2026-08-05 02:32:18.881942
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "fe2ee7e7ef73"
down_revision: str | None = "b48bb9bf94bd"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "payload_library",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("category", sa.String(length=48), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("payload", sa.Text(), nullable=False),
        sa.Column("description", sa.String(length=500), nullable=True),
        sa.Column("is_builtin", sa.Boolean(), server_default=sa.text("false"), nullable=False),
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
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payload_library")),
    )
    op.create_index("ix_payload_library_category", "payload_library", ["category"], unique=False)
    op.create_index(
        op.f("ix_payload_library_created_at"), "payload_library", ["created_at"], unique=False
    )
    op.create_table(
        "saved_requests",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=True),
        sa.Column("lab_id", sa.Uuid(), nullable=True),
        sa.Column("service_name", sa.String(length=120), nullable=False),
        sa.Column("method", sa.String(length=10), server_default="GET", nullable=False),
        sa.Column("port", sa.Integer(), server_default="80", nullable=False),
        sa.Column("path", sa.String(length=2000), server_default="/", nullable=False),
        sa.Column(
            "headers",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column("body", sa.Text(), nullable=True),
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
        sa.ForeignKeyConstraint(
            ["lab_id"], ["labs.id"], name=op.f("fk_saved_requests_lab_id_labs"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_saved_requests_owner_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_saved_requests")),
    )
    op.create_index(
        op.f("ix_saved_requests_created_at"), "saved_requests", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_saved_requests_owner_id"), "saved_requests", ["owner_id"], unique=False
    )
    op.create_index(
        "ix_saved_requests_owner_lab", "saved_requests", ["owner_id", "lab_id"], unique=False
    )
    op.create_table(
        "exposures",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("lab_id", sa.Uuid(), nullable=False),
        sa.Column("service_id", sa.Uuid(), nullable=False),
        sa.Column("service_name", sa.String(length=120), nullable=False),
        sa.Column("host_port", sa.Integer(), nullable=False),
        sa.Column("container_port", sa.Integer(), nullable=False),
        sa.Column("network_name", sa.String(length=200), nullable=True),
        sa.Column("status", sa.String(length=16), server_default="active", nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_reason", sa.String(length=200), nullable=True),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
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
        sa.CheckConstraint("host_port > 0", name=op.f("ck_exposures_exposure_port_positive")),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_exposures_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["lab_id"], ["labs.id"], name=op.f("fk_exposures_lab_id_labs"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["service_id"],
            ["lab_services.id"],
            name=op.f("fk_exposures_service_id_lab_services"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_exposures")),
    )
    op.create_index("ix_exposures_active", "exposures", ["status", "expires_at"], unique=False)
    op.create_index(op.f("ix_exposures_created_at"), "exposures", ["created_at"], unique=False)
    op.create_index("ix_exposures_lab", "exposures", ["lab_id"], unique=False)
    op.create_index(op.f("ix_exposures_service_id"), "exposures", ["service_id"], unique=False)
    op.create_index(op.f("ix_exposures_status"), "exposures", ["status"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_exposures_status"), table_name="exposures")
    op.drop_index(op.f("ix_exposures_service_id"), table_name="exposures")
    op.drop_index("ix_exposures_lab", table_name="exposures")
    op.drop_index(op.f("ix_exposures_created_at"), table_name="exposures")
    op.drop_index("ix_exposures_active", table_name="exposures")
    op.drop_table("exposures")
    op.drop_index("ix_saved_requests_owner_lab", table_name="saved_requests")
    op.drop_index(op.f("ix_saved_requests_owner_id"), table_name="saved_requests")
    op.drop_index(op.f("ix_saved_requests_created_at"), table_name="saved_requests")
    op.drop_table("saved_requests")
    op.drop_index(op.f("ix_payload_library_created_at"), table_name="payload_library")
    op.drop_index("ix_payload_library_category", table_name="payload_library")
    op.drop_table("payload_library")
