# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""image builds and per-job lease

Adds `image_builds` and one column on `jobs`.

`image_builds` is its own table rather than fields on `jobs` for the same reason
`image_scans` is: the *work* is a job, but the artefact outlives it and is asked
different questions. "What did I build, and does the log still explain why it
failed" is not "is there a pending job" (ADR-0053).

`jobs.lease_seconds` is nullable, meaning "use the global default" — which is
what every existing job wants, so no backfill. A build can legitimately run for
twenty minutes; under one global lease the only options were reclaiming it
mid-flight (a second worker starting a duplicate build) or stretching every
job's crash-recovery window to the slowest one.

Revision ID: 85433733c142
Revises: a7c1d3e94f22
Created: 2026-08-04 17:57:25.227513
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "85433733c142"
down_revision: str | None = "a7c1d3e94f22"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: JSON on SQLite, JSONB on PostgreSQL — the repo-wide `JSONVariant`, rendered
#: as its SQL equivalent per ADR-0043 so a migration never imports app code.
_JSON = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "image_builds",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("reference", sa.String(length=400), nullable=False),
        sa.Column("dockerfile", sa.Text(), nullable=False),
        sa.Column("build_context", _JSON, server_default=sa.text("'[]'"), nullable=False),
        sa.Column("build_args", _JSON, server_default=sa.text("'{}'"), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="queued", nullable=False),
        sa.Column("status_message", sa.String(length=1000), nullable=True),
        # Text, not a storage object: a build log is small, is read by offset
        # while still being written, and is useless once separated from the row
        # that explains what it was building.
        sa.Column("log", sa.Text(), server_default="", nullable=False),
        sa.Column("image_id", sa.String(length=120), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=True),
        sa.Column("requested_by_id", sa.Uuid(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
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
        # SET NULL rather than CASCADE on both: a build record must survive the
        # job being reaped and the requester being deleted. Losing the history
        # of what was built because a user left is the wrong trade.
        sa.ForeignKeyConstraint(
            ["job_id"], ["jobs.id"], name=op.f("fk_image_builds_job_id_jobs"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["requested_by_id"],
            ["users.id"],
            name=op.f("fk_image_builds_requested_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_image_builds")),
    )
    op.create_index(
        op.f("ix_image_builds_created_at"), "image_builds", ["created_at"], unique=False
    )
    op.create_index("ix_image_builds_reference", "image_builds", ["reference"], unique=False)
    op.create_index(op.f("ix_image_builds_status"), "image_builds", ["status"], unique=False)

    # Nullable: null means "the global default", so existing rows need nothing.
    op.add_column("jobs", sa.Column("lease_seconds", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("jobs", "lease_seconds")
    op.drop_index(op.f("ix_image_builds_status"), table_name="image_builds")
    op.drop_index("ix_image_builds_reference", table_name="image_builds")
    op.drop_index(op.f("ix_image_builds_created_at"), table_name="image_builds")
    op.drop_table("image_builds")
