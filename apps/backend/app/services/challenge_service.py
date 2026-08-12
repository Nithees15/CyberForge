# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Challenges, flags and submissions.

Three decisions here are load-bearing and none is obvious from the code alone.

**Flags never appear in a response.** Not in a challenge payload, not in a lab
payload, not in an audit record, not in an error message. A challenge's
description is public; its answer is not, and the two live on the same row, so
every serialiser here is explicit about what it emits (ADR-0060).

**Two comparison paths, for two different problems** (ADR-0061). An
author-chosen static flag is a low-entropy secret that a leaked database would
let someone dictionary-attack, so it gets **Argon2id** through the same hasher
passwords use. A per-instance flag is a server-generated uniform 128-bit value:
Argon2 buys nothing against that and would cost ~50 ms of CPU per submission for
no benefit, so it gets **sha256 + `compare_digest`**.

**Rate limiting needs both layers.** The per-identity tier the platform already
has is not enough: a player with forty challenges open can brute-force any one
of them at forty times the intended rate, because each request is against a
different resource. A per-`(user, challenge)` attempt counter is the one that
actually bounds guessing.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.crypto import SecretBox
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError
from app.core.logging import get_logger
from app.core.permissions import Permission
from app.core.security import compare_digest, hash_password, verify_password
from app.db.base import utcnow
from app.models.challenge import (
    Challenge,
    ChallengeInstance,
    CtfEvent,
    Hint,
    HintUnlock,
    Submission,
)
from app.models.enums import AuditAction
from app.models.user import User
from app.services.audit_service import EventRecorder, RequestContext

logger = get_logger(__name__)

#: Per-instance flags are encrypted under their own purpose, isolated from
#: every other secret the platform stores.
flag_box = SecretBox("challenge-flag")

#: 128 bits, hex-encoded. Uniform randomness is what makes a fast hash the
#: correct choice for these (ADR-0061).
FLAG_ENTROPY_BYTES = 16


def generate_flag(prefix: str = "CYBERFORGE") -> str:
    return f"{prefix}{{{secrets.token_hex(FLAG_ENTROPY_BYTES)}}}"


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _normalise(value: str, *, case_insensitive: bool) -> str:
    """Trim, and optionally fold case.

    Surrounding whitespace is forgiven because a pasted flag almost always
    carries a trailing newline, and "you had it right but pressed Enter in the
    wrong place" is not a wrong answer.
    """
    cleaned = value.strip()
    return cleaned.lower() if case_insensitive else cleaned


class ChallengeService:
    """Authoring, instantiation and grading."""

    def __init__(self, session: AsyncSession, settings: Settings | None = None) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.events = EventRecorder(session)

    # ------------------------------------------------------------------ read
    async def get(self, challenge_id: uuid.UUID) -> Challenge:
        row = await self.session.get(Challenge, challenge_id)
        if row is None or row.is_deleted:
            raise NotFoundError("Challenge", challenge_id)
        return row

    async def get_by_slug(self, slug: str) -> Challenge | None:
        result: Challenge | None = await self.session.scalar(
            sa.select(Challenge).where(Challenge.slug == slug, Challenge.deleted_at.is_(None))
        )
        return result

    async def list_visible(
        self, *, actor: User, event_id: uuid.UUID | None = None
    ) -> list[Challenge]:
        """Challenges a player may see.

        Unpublished ones are hidden from players outright — listing a challenge
        before its event begins leaks both its existence and its category.
        """
        statement = sa.select(Challenge).where(Challenge.deleted_at.is_(None))
        if event_id is not None:
            statement = statement.where(Challenge.event_id == event_id)
        if not actor.has_permission(Permission.CHALLENGE_MANAGE):
            statement = statement.where(Challenge.is_published.is_(True))
        result = await self.session.execute(
            statement.order_by(Challenge.category, Challenge.points)
        )
        return list(result.scalars().all())

    # ------------------------------------------------------------- authoring
    async def set_static_flag(self, challenge: Challenge, flag: str) -> None:
        """Store an author-chosen flag.

        Argon2id, because this is a human-chosen secret and a leaked database
        should not yield it to a wordlist.
        """
        if challenge.flag_mode != "static":
            raise ConflictError(
                "This challenge generates a flag per player, so it has no single answer to set.",
                code="wrong_flag_mode",
            )
        challenge.flag_hash = hash_password(
            _normalise(flag, case_insensitive=challenge.flag_case_insensitive)
        )

    # --------------------------------------------------------- instantiation
    async def instance_for(self, challenge: Challenge, *, actor: User) -> ChallengeInstance:
        """This player's instance, created on first request.

        Idempotent: a unique constraint on `(challenge, user)` means a double
        click cannot produce two instances with two different flags, which would
        make one of them permanently unsolvable.
        """
        existing = await self.session.scalar(
            sa.select(ChallengeInstance).where(
                ChallengeInstance.challenge_id == challenge.id,
                ChallengeInstance.user_id == actor.id,
            )
        )
        if existing is not None:
            return existing

        instance = ChallengeInstance(challenge_id=challenge.id, user_id=actor.id)
        if challenge.flag_mode == "per_instance":
            flag = generate_flag()
            # sha256, not Argon2: 128 bits of uniform entropy is not
            # dictionary-attackable, and a slow hash on every submission would
            # cost real latency for no security gain (ADR-0061).
            instance.flag_hash = _sha256(_normalise(flag, case_insensitive=False))
            # Its own `SecretBox` purpose, so a ciphertext produced here can
            # never be decrypted with the TOTP or webhook key and vice versa.
            instance.flag_encrypted = flag_box.encrypt(flag)

        self.session.add(instance)
        await self.session.flush()
        return instance

    def decrypt_flag(self, instance: ChallengeInstance) -> str | None:
        """The plaintext flag, for an instructor who needs to see it.

        Deliberately a separate call rather than a field on any response — it is
        only ever reached from an endpoint that has checked `challenge:manage`.
        """
        return flag_box.decrypt(instance.flag_encrypted) if instance.flag_encrypted else None

    # ---------------------------------------------------------------- submit
    async def submit(
        self,
        challenge: Challenge,
        answer: str,
        *,
        actor: User,
        request: RequestContext | None = None,
    ) -> dict[str, Any]:
        """Grade one answer.

        Returns a verdict. Never returns, logs or audits the submitted value.
        """
        await self._require_open(challenge)
        await self._require_prerequisites(challenge, actor)

        instance = await self.instance_for(challenge, actor=actor)
        if instance.is_solved:
            return {
                "correct": True,
                "already_solved": True,
                "points_awarded": instance.awarded_points or 0,
                "detail": "You have already solved this challenge.",
            }

        attempt = instance.attempts + 1
        if challenge.max_attempts and attempt > challenge.max_attempts:
            raise PermissionDeniedError(
                f"You have used all {challenge.max_attempts} attempts for this challenge."
            )

        submitted = _normalise(answer, case_insensitive=challenge.flag_case_insensitive)
        correct = self._matches(challenge, instance, submitted)

        instance.attempts = attempt
        points = 0
        if correct:
            points = await self.current_points(challenge)
            instance.solved_at = utcnow()
            instance.awarded_points = points

        self.session.add(
            Submission(
                challenge_id=challenge.id,
                user_id=actor.id,
                # Resolved now and denormalised onto the row: a later
                # membership change must not retroactively move points between
                # teams (ADR-0062).
                team_id=await self._team_of(actor),
                instance_id=instance.id,
                correct=correct,
                attempt_number=attempt,
                # A hash, never the value. A near-miss typo followed by the
                # right answer would otherwise put the flag in the record.
                value_hash=_sha256(submitted),
                points_awarded=points,
                ip_address=request.ip_address if request else None,
            )
        )
        await self.session.flush()

        await self.events.emit(
            action=AuditAction.CHALLENGE_SUBMITTED,
            verb="submitted an answer to",
            summary=(
                f"{actor.display_name} {'solved' if correct else 'attempted'} "
                f"challenge '{challenge.name}' (attempt {attempt})"
            ),
            actor=actor,
            resource_type="challenge",
            resource_id=challenge.id,
            resource_label=challenge.name,
            icon="flag",
            # `correct` and the attempt number, never the value — enough to see
            # a brute-force pattern, useless for recovering the flag.
            context={"correct": correct, "attempt": attempt, "points": points},
            request=request,
        )

        return {
            "correct": correct,
            "already_solved": False,
            "points_awarded": points,
            "attempts_used": attempt,
            "attempts_remaining": (
                max(0, challenge.max_attempts - attempt) if challenge.max_attempts else None
            ),
            # Deliberately says nothing about *how* wrong it was. "Close" is a
            # side channel.
            "detail": "Correct." if correct else "That is not the flag.",
        }

    async def _team_of(self, actor: User) -> uuid.UUID | None:
        """The user's team at this moment, or None.

        First membership by creation, so the answer is stable rather than
        whichever row the database happened to return.
        """
        from app.models.identity import TeamMember  # noqa: PLC0415

        team_id: uuid.UUID | None = await self.session.scalar(
            sa.select(TeamMember.team_id)
            .where(TeamMember.user_id == actor.id)
            .order_by(TeamMember.created_at)
            .limit(1)
        )
        return team_id

    def _matches(self, challenge: Challenge, instance: ChallengeInstance, submitted: str) -> bool:
        """Compare, on whichever of the two paths applies."""
        if challenge.flag_mode == "per_instance":
            if not instance.flag_hash:
                return False
            # Constant-time even though both sides are hashes: the comparison is
            # cheap and a timing-distinguishable one is a habit not worth having.
            return compare_digest(_sha256(submitted), instance.flag_hash)

        if not challenge.flag_hash:
            return False
        return verify_password(submitted, challenge.flag_hash)

    async def _require_open(self, challenge: Challenge) -> None:
        if not challenge.is_published:
            raise NotFoundError("Challenge", challenge.id)
        if challenge.event_id is None:
            return

        event = await self.session.get(CtfEvent, challenge.event_id)
        if event is None:
            return
        now = utcnow()
        if event.starts_at and now < event.starts_at:
            raise ConflictError(f"'{event.name}' has not started yet.", code="event_not_started")
        if event.ends_at and now > event.ends_at:
            raise ConflictError(f"'{event.name}' has ended.", code="event_ended")

    async def _require_prerequisites(self, challenge: Challenge, actor: User) -> None:
        required = [uuid.UUID(str(x)) for x in (challenge.prerequisite_ids or [])]
        if not required:
            return
        solved = set(
            (
                await self.session.execute(
                    sa.select(ChallengeInstance.challenge_id).where(
                        ChallengeInstance.user_id == actor.id,
                        ChallengeInstance.challenge_id.in_(required),
                        ChallengeInstance.solved_at.is_not(None),
                    )
                )
            )
            .scalars()
            .all()
        )
        if missing := [r for r in required if r not in solved]:
            raise PermissionDeniedError(
                f"Solve {len(missing)} earlier challenge(s) before attempting this one."
            )

    # --------------------------------------------------------------- scoring
    async def current_points(self, challenge: Challenge) -> int:
        """What a solve is worth *right now*.

        Computed, never stored. Under dynamic scoring the value decays with the
        solve count, and mutating a stored number would mean back-filling every
        past solve every time someone new solved it (ADR-0062).
        """
        if challenge.event_id is None:
            return challenge.points
        event = await self.session.get(CtfEvent, challenge.event_id)
        if event is None or event.scoring_mode != "dynamic":
            return challenge.points

        solves = await self.session.scalar(
            sa.select(sa.func.count())
            .select_from(ChallengeInstance)
            .where(
                ChallengeInstance.challenge_id == challenge.id,
                ChallengeInstance.solved_at.is_not(None),
            )
        )
        return decay(challenge.points, challenge.minimum_points, int(solves or 0))

    # ----------------------------------------------------------------- hints
    async def unlock_hint(
        self, hint_id: uuid.UUID, *, actor: User, request: RequestContext | None = None
    ) -> Hint:
        """Buy a hint. Idempotent — paying twice for the same one is a bug."""
        hint = await self.session.get(Hint, hint_id)
        if hint is None:
            raise NotFoundError("Hint", hint_id)

        existing = await self.session.scalar(
            sa.select(HintUnlock).where(
                HintUnlock.hint_id == hint_id, HintUnlock.user_id == actor.id
            )
        )
        if existing is not None:
            return hint

        # The cost is captured here. Changing a hint's price later must not
        # change what someone already paid.
        self.session.add(HintUnlock(hint_id=hint_id, user_id=actor.id, cost_paid=hint.cost))
        await self.session.flush()

        await self.events.emit(
            action=AuditAction.CHALLENGE_HINT_UNLOCKED,
            verb="unlocked a hint for",
            summary=f"{actor.display_name} unlocked a hint (cost {hint.cost})",
            actor=actor,
            resource_type="challenge",
            resource_id=hint.challenge_id,
            icon="lightbulb",
            context={"hint_id": str(hint_id), "cost": hint.cost},
            request=request,
        )
        return hint

    async def unlocked_hint_ids(self, actor: User) -> set[uuid.UUID]:
        result = await self.session.execute(
            sa.select(HintUnlock.hint_id).where(HintUnlock.user_id == actor.id)
        )
        return set(result.scalars().all())


def decay(base: int, floor: int, solves: int) -> int:
    """Dynamic value after ``solves`` solves.

    A simple decay rather than a tuned curve: the point is that an easy
    challenge everyone solves is worth less than one only two people did, and
    any monotonic function with a floor expresses that. Anything more elaborate
    is a knob nobody will calibrate.

    The first solver always gets the full value, which is what makes the
    mechanic feel fair rather than punitive.
    """
    if solves <= 1:
        return base
    value = int(base - (base - floor) * (min(solves, 50) - 1) / 49)
    return max(floor, min(base, value))
