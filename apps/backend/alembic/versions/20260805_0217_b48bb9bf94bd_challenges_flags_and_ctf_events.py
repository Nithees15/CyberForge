# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""challenges flags and ctf events

Six tables for a new bounded context.

**A flag cannot live on a Lab or a LabTemplate.** `to_detail_dict` returns
`config` verbatim and a lab's owner can edit their own lab; `LabTemplate.spec`
is dumped into every template response and into the export document. Either
would hand the answer to the person meant to find it — hence separate rows with
the flag hashed (ADR-0060).

`challenge_instances` is unique on `(challenge_id, user_id)`: a double click
must not produce two instances with two different flags, which would leave one
permanently unsolvable.

`submissions.value_hash` is a hash, never the value. A near-miss typo followed
by the correct answer would otherwise put the flag in the record (ADR-0061).

Revision ID: b48bb9bf94bd
Revises: c4b8e21d7a90
Created: 2026-08-05 02:17:16.502582
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b48bb9bf94bd"
down_revision: str | None = "c4b8e21d7a90"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ctf_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("slug", sa.String(length=120), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("freeze_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("scoring_mode", sa.String(length=16), server_default="static", nullable=False),
        sa.Column(
            "scoreboard_mode", sa.String(length=16), server_default="individual", nullable=False
        ),
        sa.Column("is_published", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "config",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column(
            "extra",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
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
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ctf_events")),
        sa.UniqueConstraint("slug", name="uq_ctf_events_slug"),
    )
    op.create_index(op.f("ix_ctf_events_created_at"), "ctf_events", ["created_at"], unique=False)
    op.create_index(op.f("ix_ctf_events_deleted_at"), "ctf_events", ["deleted_at"], unique=False)
    op.create_table(
        "challenges",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("slug", sa.String(length=120), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("category", sa.String(length=48), server_default="misc", nullable=False),
        sa.Column("difficulty", sa.String(length=24), server_default="beginner", nullable=False),
        sa.Column("points", sa.Integer(), server_default="100", nullable=False),
        sa.Column("minimum_points", sa.Integer(), server_default="10", nullable=False),
        sa.Column("template_id", sa.Uuid(), nullable=True),
        sa.Column("flag_mode", sa.String(length=16), server_default="static", nullable=False),
        sa.Column("flag_hash", sa.String(length=200), nullable=True),
        sa.Column("flag_delivery", sa.String(length=16), server_default="file", nullable=False),
        sa.Column("flag_path", sa.String(length=400), server_default="/flag.txt", nullable=False),
        sa.Column(
            "flag_case_insensitive", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column("max_attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=True),
        sa.Column("is_published", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "prerequisite_ids",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            server_default=sa.text("'[]'"),
            nullable=False,
        ),
        sa.Column("author_id", sa.Uuid(), nullable=True),
        sa.Column(
            "extra",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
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
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("points >= 0", name=op.f("ck_challenges_challenge_points_non_negative")),
        sa.ForeignKeyConstraint(
            ["author_id"],
            ["users.id"],
            name=op.f("fk_challenges_author_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["event_id"],
            ["ctf_events.id"],
            name=op.f("fk_challenges_event_id_ctf_events"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["template_id"],
            ["lab_templates.id"],
            name=op.f("fk_challenges_template_id_lab_templates"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_challenges")),
        sa.UniqueConstraint("slug", name="uq_challenges_slug"),
    )
    op.create_index(op.f("ix_challenges_category"), "challenges", ["category"], unique=False)
    op.create_index(op.f("ix_challenges_created_at"), "challenges", ["created_at"], unique=False)
    op.create_index(op.f("ix_challenges_deleted_at"), "challenges", ["deleted_at"], unique=False)
    op.create_index(
        "ix_challenges_event_category", "challenges", ["event_id", "category"], unique=False
    )
    op.create_index(op.f("ix_challenges_event_id"), "challenges", ["event_id"], unique=False)
    op.create_index(
        op.f("ix_challenges_is_published"), "challenges", ["is_published"], unique=False
    )
    op.create_table(
        "hints",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("challenge_id", sa.Uuid(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("cost", sa.Integer(), server_default="0", nullable=False),
        sa.Column("position", sa.Integer(), server_default="0", nullable=False),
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
            ["challenge_id"],
            ["challenges.id"],
            name=op.f("fk_hints_challenge_id_challenges"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_hints")),
    )
    op.create_index(op.f("ix_hints_challenge_id"), "hints", ["challenge_id"], unique=False)
    op.create_index("ix_hints_challenge_order", "hints", ["challenge_id", "position"], unique=False)
    op.create_index(op.f("ix_hints_created_at"), "hints", ["created_at"], unique=False)
    op.create_table(
        "hint_unlocks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("hint_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("cost_paid", sa.Integer(), server_default="0", nullable=False),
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
            ["hint_id"],
            ["hints.id"],
            name=op.f("fk_hint_unlocks_hint_id_hints"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_hint_unlocks_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_hint_unlocks")),
        sa.UniqueConstraint("hint_id", "user_id", name="uq_hint_unlock_per_user"),
    )
    op.create_index(
        op.f("ix_hint_unlocks_created_at"), "hint_unlocks", ["created_at"], unique=False
    )
    op.create_index(op.f("ix_hint_unlocks_hint_id"), "hint_unlocks", ["hint_id"], unique=False)
    op.create_index(op.f("ix_hint_unlocks_user_id"), "hint_unlocks", ["user_id"], unique=False)
    op.create_table(
        "challenge_instances",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("challenge_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("lab_id", sa.Uuid(), nullable=True),
        sa.Column("flag_hash", sa.String(length=200), nullable=True),
        sa.Column("flag_encrypted", sa.Text(), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("solved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("awarded_points", sa.Integer(), nullable=True),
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
            ["challenge_id"],
            ["challenges.id"],
            name=op.f("fk_challenge_instances_challenge_id_challenges"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["lab_id"],
            ["labs.id"],
            name=op.f("fk_challenge_instances_lab_id_labs"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_challenge_instances_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_challenge_instances")),
        sa.UniqueConstraint("challenge_id", "user_id", name="uq_instance_per_player"),
    )
    op.create_index(
        op.f("ix_challenge_instances_challenge_id"),
        "challenge_instances",
        ["challenge_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_challenge_instances_created_at"),
        "challenge_instances",
        ["created_at"],
        unique=False,
    )
    op.create_index("ix_challenge_instances_user", "challenge_instances", ["user_id"], unique=False)
    op.create_table(
        "submissions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("challenge_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("team_id", sa.Uuid(), nullable=True),
        sa.Column("instance_id", sa.Uuid(), nullable=True),
        sa.Column("correct", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("attempt_number", sa.Integer(), server_default="1", nullable=False),
        sa.Column("value_hash", sa.String(length=64), nullable=False),
        sa.Column("points_awarded", sa.Integer(), server_default="0", nullable=False),
        sa.Column("ip_address", sa.String(length=64), nullable=True),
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
            ["challenge_id"],
            ["challenges.id"],
            name=op.f("fk_submissions_challenge_id_challenges"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["instance_id"],
            ["challenge_instances.id"],
            name=op.f("fk_submissions_instance_id_challenge_instances"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["team_id"],
            ["teams.id"],
            name=op.f("fk_submissions_team_id_teams"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_submissions_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_submissions")),
    )
    op.create_index(
        "ix_submissions_challenge_created",
        "submissions",
        ["challenge_id", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_submissions_challenge_id"), "submissions", ["challenge_id"], unique=False
    )
    op.create_index(op.f("ix_submissions_correct"), "submissions", ["correct"], unique=False)
    op.create_index(op.f("ix_submissions_created_at"), "submissions", ["created_at"], unique=False)
    op.create_index(op.f("ix_submissions_team_id"), "submissions", ["team_id"], unique=False)
    op.create_index(
        "ix_submissions_user_challenge", "submissions", ["user_id", "challenge_id"], unique=False
    )
    op.create_index(op.f("ix_submissions_user_id"), "submissions", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_submissions_user_id"), table_name="submissions")
    op.drop_index("ix_submissions_user_challenge", table_name="submissions")
    op.drop_index(op.f("ix_submissions_team_id"), table_name="submissions")
    op.drop_index(op.f("ix_submissions_created_at"), table_name="submissions")
    op.drop_index(op.f("ix_submissions_correct"), table_name="submissions")
    op.drop_index(op.f("ix_submissions_challenge_id"), table_name="submissions")
    op.drop_index("ix_submissions_challenge_created", table_name="submissions")
    op.drop_table("submissions")
    op.drop_index("ix_challenge_instances_user", table_name="challenge_instances")
    op.drop_index(op.f("ix_challenge_instances_created_at"), table_name="challenge_instances")
    op.drop_index(op.f("ix_challenge_instances_challenge_id"), table_name="challenge_instances")
    op.drop_table("challenge_instances")
    op.drop_index(op.f("ix_hint_unlocks_user_id"), table_name="hint_unlocks")
    op.drop_index(op.f("ix_hint_unlocks_hint_id"), table_name="hint_unlocks")
    op.drop_index(op.f("ix_hint_unlocks_created_at"), table_name="hint_unlocks")
    op.drop_table("hint_unlocks")
    op.drop_index(op.f("ix_hints_created_at"), table_name="hints")
    op.drop_index("ix_hints_challenge_order", table_name="hints")
    op.drop_index(op.f("ix_hints_challenge_id"), table_name="hints")
    op.drop_table("hints")
    op.drop_index(op.f("ix_challenges_is_published"), table_name="challenges")
    op.drop_index(op.f("ix_challenges_event_id"), table_name="challenges")
    op.drop_index("ix_challenges_event_category", table_name="challenges")
    op.drop_index(op.f("ix_challenges_deleted_at"), table_name="challenges")
    op.drop_index(op.f("ix_challenges_created_at"), table_name="challenges")
    op.drop_index(op.f("ix_challenges_category"), table_name="challenges")
    op.drop_table("challenges")
    op.drop_index(op.f("ix_ctf_events_deleted_at"), table_name="ctf_events")
    op.drop_index(op.f("ix_ctf_events_created_at"), table_name="ctf_events")
    op.drop_table("ctf_events")
