# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Template discovery and guided labs: tags, ATT&CK ids, brief and success check.

Two columns on ``lab_templates``:

* ``tags``   — free-form labels for discovery (``["web", "sqli"]``).
* ``attack`` — MITRE ATT&CK technique **ids** (``["T1190"]``). Ids only: names
  are revised between ATT&CK versions, ids are stable, so storing the name
  would guarantee drift against any external index linking the same technique.

Both default to ``'[]'`` with a server default, so existing rows are valid the
moment the column exists and no back-fill is needed.

``brief_markdown`` and ``success_check`` live inside the existing ``spec``
document rather than in columns of their own — ``spec`` is already the portable
unit that export/import round-trips, and a guided lab that loses its brief when
exported would not be portable in any useful sense.

Revision ID: a7c1d3e94f22
Revises: 33e574c5326e
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "a7c1d3e94f22"
down_revision: str | None = "33e574c5326e"
branch_labels: str | None = None
depends_on: str | None = None

#: Matches `app.db.base.JSONVariant` so the migration and the model agree.
JSON_VARIANT = sa.JSON().with_variant(JSONB, "postgresql")


def upgrade() -> None:
    op.add_column(
        "lab_templates",
        sa.Column("tags", JSON_VARIANT, nullable=False, server_default=sa.text("'[]'")),
    )
    op.add_column(
        "lab_templates",
        sa.Column("attack", JSON_VARIANT, nullable=False, server_default=sa.text("'[]'")),
    )


def downgrade() -> None:
    op.drop_column("lab_templates", "attack")
    op.drop_column("lab_templates", "tags")
