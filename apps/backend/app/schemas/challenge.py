# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Challenge, submission and scoreboard schemas.

Every response model here is written out explicitly rather than derived from the
model, because the one thing that must never appear in any of them is the flag —
and a `from_attributes` model that picks up a new column automatically is
exactly how that would happen (ADR-0060).
"""

from __future__ import annotations

from datetime import datetime

from pydantic import Field, field_validator, model_validator

from app.schemas.common import SchemaBase, StrictSchemaBase


class ChallengeCreate(StrictSchemaBase):
    name: str = Field(min_length=1, max_length=200)
    slug: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=20_000)
    category: str = Field(default="misc", max_length=48)
    difficulty: str = Field(default="beginner", max_length=24)
    points: int = Field(default=100, ge=0, le=100_000)
    minimum_points: int = Field(default=10, ge=0, le=100_000)
    template_id: str | None = None
    event_id: str | None = None

    flag_mode: str = Field(default="static", pattern="^(static|per_instance)$")
    #: Only meaningful for `static`. Write-only — it is never echoed back.
    flag: str | None = Field(default=None, max_length=500)
    flag_delivery: str = Field(default="file", pattern="^(file|env)$")
    flag_path: str = Field(default="/flag.txt", max_length=400)
    flag_case_insensitive: bool = False
    #: Zero means unlimited.
    max_attempts: int = Field(default=0, ge=0, le=1000)
    prerequisite_ids: list[str] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def _coherent(self) -> ChallengeCreate:
        if self.flag_mode == "static" and not self.flag:
            raise ValueError("A static challenge needs a flag; nothing could ever solve it")
        if self.flag_mode == "per_instance" and self.flag:
            raise ValueError(
                "A per-instance challenge generates its own flag, so setting one would be ignored"
            )
        if self.minimum_points > self.points:
            raise ValueError("minimum_points cannot exceed points")
        return self

    @field_validator("flag_path")
    @classmethod
    def _absolute(cls, value: str) -> str:
        if not value.startswith("/"):
            raise ValueError("flag_path must be absolute — it is a path inside the container")
        return value


class ChallengeUpdate(StrictSchemaBase):
    name: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=20_000)
    category: str | None = Field(default=None, max_length=48)
    difficulty: str | None = Field(default=None, max_length=24)
    points: int | None = Field(default=None, ge=0, le=100_000)
    minimum_points: int | None = Field(default=None, ge=0, le=100_000)
    max_attempts: int | None = Field(default=None, ge=0, le=1000)
    is_published: bool | None = None
    #: Replaces a static flag. Write-only.
    flag: str | None = Field(default=None, max_length=500)


class ChallengeResponse(SchemaBase):
    """What a **player** sees.

    Note what is absent: `flag`, `flag_hash`, and anything derived from them.
    """

    id: str
    slug: str
    name: str
    description: str | None = None
    category: str
    difficulty: str
    points: int
    #: Under dynamic scoring this differs from `points` — it is what a solve is
    #: worth right now.
    current_points: int
    flag_mode: str
    max_attempts: int
    is_published: bool
    event_id: str | None = None
    solves: int = 0
    #: This viewer's state, not global.
    solved: bool = False
    attempts_used: int = 0
    created_at: datetime


class HintResponse(SchemaBase):
    id: str
    cost: int
    position: int
    #: Present only once unlocked. Absent — not null, absent — otherwise, so a
    #: client cannot distinguish "no hint text" from "not yet bought".
    body: str | None = None
    unlocked: bool = False


class SubmissionRequest(StrictSchemaBase):
    answer: str = Field(min_length=1, max_length=500)


class SubmissionResponse(SchemaBase):
    correct: bool
    already_solved: bool = False
    points_awarded: int = 0
    attempts_used: int = 0
    attempts_remaining: int | None = None
    detail: str


class ScoreboardEntry(SchemaBase):
    rank: int
    user_id: str
    username: str
    points: int
    gross_points: int
    hint_cost: int
    solves: int
    last_solve_at: datetime | None = None


class ScoreboardResponse(SchemaBase):
    event_id: str | None = None
    #: True when the viewer is seeing a frozen board. Shown in the UI, because
    #: a scoreboard that has silently stopped updating is indistinguishable
    #: from one where nobody is scoring.
    frozen: bool = False
    frozen_at: datetime | None = None
    generated_at: datetime
    entries: list[ScoreboardEntry] = Field(default_factory=list)


class ChallengeStatEntry(SchemaBase):
    challenge_id: str
    name: str
    category: str
    base_points: int
    current_points: int
    solves: int


class CtfEventCreate(StrictSchemaBase):
    name: str = Field(min_length=1, max_length=200)
    slug: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=20_000)
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    freeze_at: datetime | None = None
    scoring_mode: str = Field(default="static", pattern="^(static|dynamic)$")
    scoreboard_mode: str = Field(default="individual", pattern="^(individual|team)$")

    @model_validator(mode="after")
    def _ordered(self) -> CtfEventCreate:
        """Times must make sense, or the event silently never opens."""
        if self.starts_at and self.ends_at and self.ends_at <= self.starts_at:
            raise ValueError("ends_at must be after starts_at")
        if self.freeze_at and self.starts_at and self.freeze_at < self.starts_at:
            raise ValueError("freeze_at cannot be before the event starts")
        if self.freeze_at and self.ends_at and self.freeze_at > self.ends_at:
            raise ValueError("freeze_at cannot be after the event ends")
        return self


class CtfEventResponse(SchemaBase):
    id: str
    slug: str
    name: str
    description: str | None = None
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    freeze_at: datetime | None = None
    scoring_mode: str
    scoreboard_mode: str
    is_published: bool
    #: Derived, so a client does not have to compare clocks itself.
    status: str
    created_at: datetime
