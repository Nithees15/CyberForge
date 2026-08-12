# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""The scoreboard.

Two decisions make this a query rather than a subsystem (ADR-0062).

**Freeze is a read-time filter, not a snapshot.** A frozen scoreboard is
"solves before `freeze_at`", which is a `WHERE` clause. The alternative —
materialising the standings at freeze time — needs a snapshot table, a job to
populate it, a back-fill for events created after the fact, and a reconciliation
path for when the two disagree. All of that to answer a question one predicate
already answers.

**Dynamic scores are computed at read time, never mutated.** A challenge's value
falls as more people solve it. Writing the new value back would mean rewriting
every past solve on every new one, and a crash mid-rewrite leaves a scoreboard
that is simply wrong. Each solve stores what it was worth *then*; the current
value is derived.

Hint costs are subtracted during computation for the same reason: a hint bought
after a solve must not silently rewrite the solve.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.db.base import utcnow
from app.models.challenge import Challenge, ChallengeInstance, CtfEvent, Hint, HintUnlock
from app.models.user import User

logger = get_logger(__name__)


@dataclass(slots=True)
class ScoreRow:
    """One competitor's standing."""

    user_id: str
    username: str
    team_id: str | None = None
    team_name: str | None = None
    points: int = 0
    solves: int = 0
    hint_cost: int = 0
    #: When the last counted solve happened. The tiebreak: two competitors on
    #: the same score are ordered by who got there first, which is the
    #: convention every CTF uses and the only one that is not arbitrary.
    last_solve_at: datetime | None = None
    solved_challenge_ids: list[str] = field(default_factory=list)

    @property
    def net_points(self) -> int:
        """Score after hint costs. Never negative — a player who bought more
        hints than they scored is on zero, not in debt."""
        return max(0, self.points - self.hint_cost)


class ScoreboardService:
    """Computes standings. Writes nothing."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def standings(
        self,
        *,
        event_id: uuid.UUID | None = None,
        viewer: User | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        """The scoreboard, respecting freeze unless the viewer may see through it."""
        event = await self.session.get(CtfEvent, event_id) if event_id else None
        cutoff = self._cutoff(event, viewer)

        statement = (
            sa.select(
                ChallengeInstance.user_id,
                ChallengeInstance.challenge_id,
                ChallengeInstance.awarded_points,
                ChallengeInstance.solved_at,
                User.username,
            )
            .join(User, User.id == ChallengeInstance.user_id)
            .join(Challenge, Challenge.id == ChallengeInstance.challenge_id)
            .where(ChallengeInstance.solved_at.is_not(None))
        )
        if event_id is not None:
            statement = statement.where(Challenge.event_id == event_id)
        if cutoff is not None:
            # The whole of "freeze". One predicate.
            statement = statement.where(ChallengeInstance.solved_at < cutoff)

        rows: dict[str, ScoreRow] = {}
        for user_id, challenge_id, points, solved_at, username in await self.session.execute(
            statement
        ):
            key = str(user_id)
            entry = rows.setdefault(key, ScoreRow(user_id=key, username=username))
            # The value recorded at solve time, not today's — otherwise a later
            # solver's arrival would retroactively change an earlier score.
            entry.points += int(points or 0)
            entry.solves += 1
            entry.solved_challenge_ids.append(str(challenge_id))
            if entry.last_solve_at is None or (solved_at and solved_at > entry.last_solve_at):
                entry.last_solve_at = solved_at

        await self._apply_hint_costs(rows, cutoff)

        ordered = sorted(
            rows.values(),
            # Score descending, then earliest last-solve. `datetime.max` puts a
            # competitor with no timestamp last rather than first.
            key=lambda r: (-r.net_points, r.last_solve_at or datetime.max),
        )[:limit]

        return {
            "event_id": str(event_id) if event_id else None,
            "frozen": cutoff is not None,
            "frozen_at": cutoff,
            "generated_at": utcnow(),
            "entries": [
                {
                    "rank": index + 1,
                    "user_id": row.user_id,
                    "username": row.username,
                    "points": row.net_points,
                    "gross_points": row.points,
                    "hint_cost": row.hint_cost,
                    "solves": row.solves,
                    "last_solve_at": row.last_solve_at,
                }
                for index, row in enumerate(ordered)
            ],
        }

    def _cutoff(self, event: CtfEvent | None, viewer: User | None) -> datetime | None:
        """The freeze instant, or None when the viewer sees everything.

        An organiser needs the live standings to run the event; a competitor
        must not, or the freeze achieves nothing.
        """
        if event is None or event.freeze_at is None:
            return None
        if utcnow() < event.freeze_at:
            return None  # not frozen yet
        from app.core.permissions import Permission  # noqa: PLC0415

        if viewer is not None and viewer.has_permission(Permission.CHALLENGE_MANAGE):
            return None
        return event.freeze_at

    async def _apply_hint_costs(self, rows: dict[str, ScoreRow], cutoff: datetime | None) -> None:
        """Subtract what each competitor paid for hints.

        Applied here rather than written back to a stored total: a hint bought
        after a solve must not rewrite the solve.
        """
        if not rows:
            return
        statement = (
            sa.select(HintUnlock.user_id, sa.func.sum(HintUnlock.cost_paid))
            .join(Hint, Hint.id == HintUnlock.hint_id)
            .where(HintUnlock.user_id.in_([uuid.UUID(k) for k in rows]))
            .group_by(HintUnlock.user_id)
        )
        if cutoff is not None:
            # A hint bought during the freeze is hidden along with the solves,
            # or the frozen board would show a cost with no matching points.
            statement = statement.where(HintUnlock.created_at < cutoff)

        for user_id, total in await self.session.execute(statement):
            if entry := rows.get(str(user_id)):
                entry.hint_cost = int(total or 0)

    async def challenge_stats(self, *, event_id: uuid.UUID | None = None) -> list[dict[str, Any]]:
        """Solve counts and current value per challenge.

        The current value is derived from the solve count on every read, which
        is what makes dynamic scoring cheap enough to do this way.
        """
        from app.services.challenge_service import decay  # noqa: PLC0415

        statement = (
            sa.select(
                Challenge.id,
                Challenge.name,
                Challenge.category,
                Challenge.points,
                Challenge.minimum_points,
                sa.func.count(ChallengeInstance.id).filter(
                    ChallengeInstance.solved_at.is_not(None)
                ),
            )
            .outerjoin(ChallengeInstance, ChallengeInstance.challenge_id == Challenge.id)
            .where(Challenge.deleted_at.is_(None), Challenge.is_published.is_(True))
            .group_by(Challenge.id)
        )
        if event_id is not None:
            statement = statement.where(Challenge.event_id == event_id)

        event = await self.session.get(CtfEvent, event_id) if event_id else None
        dynamic = event is not None and event.scoring_mode == "dynamic"

        return [
            {
                "challenge_id": str(cid),
                "name": name,
                "category": category,
                "base_points": base,
                "current_points": decay(base, floor, int(solves)) if dynamic else base,
                "solves": int(solves),
            }
            for cid, name, category, base, floor, solves in await self.session.execute(statement)
        ]
