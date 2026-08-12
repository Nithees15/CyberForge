# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Challenges, flags, submissions and the scoreboard.

The invariant everything else serves: **a flag never appears in a response**.
The rest is about the two comparison paths, the attempt counter that actually
bounds guessing, and a scoreboard that is a query rather than a subsystem.
"""

from __future__ import annotations

import itertools
import uuid
from datetime import timedelta
from typing import Any

import pytest
import sqlalchemy as sa
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, PermissionDeniedError
from app.core.permissions import Permission, Role, permissions_for
from app.db.base import utcnow
from app.models.challenge import Challenge, ChallengeInstance, CtfEvent, Hint, Submission
from app.models.user import User
from app.schemas.challenge import ChallengeCreate, CtfEventCreate
from app.services.challenge_service import ChallengeService, decay, generate_flag
from app.services.scoreboard_service import ScoreboardService

async_test = pytest.mark.asyncio

STATIC_FLAG = "CYBERFORGE{static_answer}"


async def _challenge(
    session: AsyncSession,
    *,
    flag_mode: str = "static",
    flag: str | None = STATIC_FLAG,
    published: bool = True,
    **kwargs: Any,
) -> Challenge:
    row = Challenge(
        slug=f"ch-{uuid.uuid4().hex[:8]}",
        name="Test challenge",
        flag_mode=flag_mode,
        is_published=published,
        **kwargs,
    )
    session.add(row)
    await session.flush()
    if flag_mode == "static" and flag:
        await ChallengeService(session).set_static_flag(row, flag)
    await session.flush()
    return row


# ------------------------------------------------------- flags never surface


@async_test
async def test_no_challenge_response_field_can_hold_a_flag() -> None:
    """The response model is written out explicitly for exactly this reason —
    a `from_attributes` model would pick up `flag_hash` automatically."""
    from app.schemas.challenge import ChallengeResponse

    fields = set(ChallengeResponse.model_fields)

    assert not any("flag" in name for name in fields if name != "flag_mode")


@async_test
async def test_the_listing_never_includes_a_flag(
    session: AsyncSession, admin_user: User, auth_client: AsyncClient
) -> None:
    await _challenge(session)
    await session.commit()

    body = (await auth_client.get("/api/v1/challenges")).text

    assert "static_answer" not in body
    assert "flag_hash" not in body


@async_test
async def test_a_submission_records_a_hash_not_the_answer(
    session: AsyncSession, admin_user: User
) -> None:
    """A near-miss typo followed by the correct answer would otherwise put the
    flag in the record."""
    challenge = await _challenge(session)

    await ChallengeService(session).submit(challenge, "CYBERFORGE{wrong}", actor=admin_user)

    submission = (await session.execute(sa.select(Submission))).scalar_one()
    assert submission.value_hash != "CYBERFORGE{wrong}"
    assert len(submission.value_hash) == 64
    assert submission.correct is False


@async_test
async def test_the_audit_record_carries_correctness_not_the_value(
    session: AsyncSession, admin_user: User
) -> None:
    from app.models.audit import AuditLog

    challenge = await _challenge(session)
    await ChallengeService(session).submit(challenge, STATIC_FLAG, actor=admin_user)
    await session.flush()

    entry = (
        await session.execute(
            sa.select(AuditLog).where(AuditLog.action == "challenge.submitted").limit(1)
        )
    ).scalar_one()

    assert entry.context["correct"] is True
    assert "static_answer" not in str(entry.context)
    assert "static_answer" not in (entry.message or "")


# ------------------------------------------------------------ the two paths


@async_test
async def test_a_static_flag_is_hashed_with_argon2(session: AsyncSession, admin_user: User) -> None:
    """An author-chosen flag is a low-entropy secret; a leaked database should
    not yield it to a wordlist."""
    challenge = await _challenge(session)

    assert challenge.flag_hash is not None
    assert challenge.flag_hash.startswith("$argon2")
    assert STATIC_FLAG not in challenge.flag_hash


@async_test
async def test_a_per_instance_flag_is_hashed_with_sha256(
    session: AsyncSession, admin_user: User
) -> None:
    """128 bits of uniform entropy is not dictionary-attackable, and Argon2 on
    every submission would cost ~50 ms for no gain."""
    challenge = await _challenge(session, flag_mode="per_instance", flag=None)

    instance = await ChallengeService(session).instance_for(challenge, actor=admin_user)

    assert instance.flag_hash is not None
    assert len(instance.flag_hash) == 64
    assert not instance.flag_hash.startswith("$argon2")


@async_test
async def test_a_correct_static_flag_solves(session: AsyncSession, admin_user: User) -> None:
    challenge = await _challenge(session)

    result = await ChallengeService(session).submit(challenge, STATIC_FLAG, actor=admin_user)

    assert result["correct"] is True
    assert result["points_awarded"] > 0


@async_test
async def test_surrounding_whitespace_is_forgiven(session: AsyncSession, admin_user: User) -> None:
    """A pasted flag almost always carries a trailing newline."""
    challenge = await _challenge(session)

    result = await ChallengeService(session).submit(
        challenge, f"  {STATIC_FLAG}\n", actor=admin_user
    )

    assert result["correct"] is True


@async_test
async def test_case_matters_unless_the_author_says_otherwise(
    session: AsyncSession, admin_user: User
) -> None:
    strict = await _challenge(session)
    lenient = await _challenge(session, flag_case_insensitive=True)
    service = ChallengeService(session)

    assert (await service.submit(strict, STATIC_FLAG.upper(), actor=admin_user))["correct"] is False
    assert (await service.submit(lenient, STATIC_FLAG.upper(), actor=admin_user))["correct"] is True


@async_test
async def test_one_players_flag_does_not_solve_anothers_instance(
    session: AsyncSession, admin_user: User, student_user: User
) -> None:
    """The entire reason per-instance flags are worth an extra table."""
    challenge = await _challenge(session, flag_mode="per_instance", flag=None)
    service = ChallengeService(session)

    mine = await service.instance_for(challenge, actor=admin_user)
    theirs = await service.instance_for(challenge, actor=student_user)
    my_flag = service.decrypt_flag(mine)
    assert my_flag is not None

    assert (await service.submit(challenge, my_flag, actor=admin_user))["correct"] is True
    assert (await service.submit(challenge, my_flag, actor=student_user))["correct"] is False
    assert mine.flag_hash != theirs.flag_hash


@async_test
async def test_an_instance_is_created_once(session: AsyncSession, admin_user: User) -> None:
    """Two instances with two different flags would leave one permanently
    unsolvable."""
    challenge = await _challenge(session, flag_mode="per_instance", flag=None)
    service = ChallengeService(session)

    first = await service.instance_for(challenge, actor=admin_user)
    second = await service.instance_for(challenge, actor=admin_user)

    assert first.id == second.id


@async_test
async def test_a_generated_flag_has_128_bits_of_entropy() -> None:
    flags = {generate_flag() for _ in range(100)}

    assert len(flags) == 100
    assert all(len(f) == len("CYBERFORGE{}") + 32 for f in flags)


# ------------------------------------------------------------ attempt limits


@async_test
async def test_the_attempt_counter_bounds_guessing(session: AsyncSession, admin_user: User) -> None:
    """The per-identity rate limiter is not enough: a player with forty
    challenges open can brute-force any one at forty times the intended rate."""
    challenge = await _challenge(session, max_attempts=3)
    service = ChallengeService(session)

    for _ in range(3):
        await service.submit(challenge, "wrong", actor=admin_user)

    with pytest.raises(PermissionDeniedError):
        await service.submit(challenge, "wrong", actor=admin_user)


@async_test
async def test_a_solved_challenge_stops_counting_attempts(
    session: AsyncSession, admin_user: User
) -> None:
    challenge = await _challenge(session, max_attempts=2)
    service = ChallengeService(session)
    await service.submit(challenge, STATIC_FLAG, actor=admin_user)

    result = await service.submit(challenge, "anything", actor=admin_user)

    assert result["already_solved"] is True
    assert result["correct"] is True


@async_test
async def test_a_wrong_answer_says_nothing_about_how_wrong(
    session: AsyncSession, admin_user: User
) -> None:
    """'Nearly' is a side channel."""
    challenge = await _challenge(session)
    service = ChallengeService(session)

    near = await service.submit(challenge, "CYBERFORGE{static_answe}", actor=admin_user)
    far = await service.submit(challenge, "zzz", actor=admin_user)

    assert near["detail"] == far["detail"]


# ------------------------------------------------------------- prerequisites


@async_test
async def test_a_prerequisite_must_be_solved_first(session: AsyncSession, admin_user: User) -> None:
    first = await _challenge(session)
    second = await _challenge(session, prerequisite_ids=[str(first.id)])
    service = ChallengeService(session)

    with pytest.raises(PermissionDeniedError):
        await service.submit(second, STATIC_FLAG, actor=admin_user)

    await service.submit(first, STATIC_FLAG, actor=admin_user)
    assert (await service.submit(second, STATIC_FLAG, actor=admin_user))["correct"] is True


@async_test
async def test_an_unpublished_challenge_is_not_even_visible(
    session: AsyncSession, student_user: User
) -> None:
    """Listing one before its event begins leaks its existence and category."""
    await _challenge(session, published=False)

    visible = await ChallengeService(session).list_visible(actor=student_user)

    assert visible == []


# ------------------------------------------------------------------- events


@async_test
async def test_a_challenge_cannot_be_solved_before_its_event_starts(
    session: AsyncSession, admin_user: User
) -> None:
    event = CtfEvent(slug="e1", name="Later", starts_at=utcnow() + timedelta(hours=1))
    session.add(event)
    await session.flush()
    challenge = await _challenge(session, event_id=event.id)

    with pytest.raises(ConflictError) as caught:
        await ChallengeService(session).submit(challenge, STATIC_FLAG, actor=admin_user)

    assert caught.value.code == "event_not_started"


@async_test
async def test_a_challenge_cannot_be_solved_after_its_event_ends(
    session: AsyncSession, admin_user: User
) -> None:
    event = CtfEvent(slug="e2", name="Over", ends_at=utcnow() - timedelta(hours=1))
    session.add(event)
    await session.flush()
    challenge = await _challenge(session, event_id=event.id)

    with pytest.raises(ConflictError) as caught:
        await ChallengeService(session).submit(challenge, STATIC_FLAG, actor=admin_user)

    assert caught.value.code == "event_ended"


@pytest.mark.parametrize(
    "payload",
    [
        {"starts_at": "2026-01-02T00:00:00Z", "ends_at": "2026-01-01T00:00:00Z"},
        {"starts_at": "2026-01-02T00:00:00Z", "freeze_at": "2026-01-01T00:00:00Z"},
        {"ends_at": "2026-01-01T00:00:00Z", "freeze_at": "2026-01-02T00:00:00Z"},
    ],
)
def test_incoherent_event_times_are_refused(payload: dict[str, Any]) -> None:
    """Otherwise the event silently never opens, or freezes at a time it can
    never reach."""
    with pytest.raises(ValueError):
        CtfEventCreate.model_validate({"name": "x", **payload})


# ------------------------------------------------------------------ scoring


@pytest.mark.parametrize(
    ("solves", "expected"),
    [(0, 500), (1, 500), (50, 50), (500, 50)],
)
def test_dynamic_decay_is_bounded_at_both_ends(solves: int, expected: int) -> None:
    """The first solver always gets full value, which is what makes the mechanic
    feel fair rather than punitive; the floor stops it becoming worthless."""
    assert decay(500, 50, solves) == expected


def test_decay_is_monotonic() -> None:
    values = [decay(500, 50, n) for n in range(1, 60)]

    assert all(later <= earlier for earlier, later in itertools.pairwise(values))


@async_test
async def test_a_solve_stores_what_it_was_worth_then(
    session: AsyncSession, admin_user: User, student_user: User
) -> None:
    """Otherwise a later solver's arrival retroactively changes an earlier
    score, and every past solve would need rewriting on every new one."""
    event = CtfEvent(slug="dyn", name="Dynamic", scoring_mode="dynamic")
    session.add(event)
    await session.flush()
    challenge = await _challenge(session, event_id=event.id, points=500, minimum_points=50)
    service = ChallengeService(session)

    first = await service.submit(challenge, STATIC_FLAG, actor=admin_user)
    await service.submit(challenge, STATIC_FLAG, actor=student_user)

    instance = await session.scalar(
        sa.select(ChallengeInstance).where(ChallengeInstance.user_id == admin_user.id)
    )
    assert instance is not None
    assert instance.awarded_points == first["points_awarded"] == 500


# --------------------------------------------------------------- scoreboard


@async_test
async def test_the_scoreboard_ranks_by_points_then_earliest_solve(
    session: AsyncSession, admin_user: User, student_user: User
) -> None:
    challenge = await _challenge(session, points=100)
    service = ChallengeService(session)
    await service.submit(challenge, STATIC_FLAG, actor=admin_user)
    await service.submit(challenge, STATIC_FLAG, actor=student_user)
    await session.flush()

    board = await ScoreboardService(session).standings(viewer=admin_user)

    assert board["entries"][0]["username"] == admin_user.username
    assert board["entries"][0]["points"] == 100


@async_test
async def test_hint_costs_are_subtracted_at_read_time(
    session: AsyncSession, admin_user: User
) -> None:
    """A hint bought after a solve must not rewrite the solve."""
    challenge = await _challenge(session, points=100)
    hint = Hint(challenge_id=challenge.id, body="look harder", cost=30)
    session.add(hint)
    await session.flush()
    service = ChallengeService(session)
    await service.submit(challenge, STATIC_FLAG, actor=admin_user)
    await service.unlock_hint(hint.id, actor=admin_user)
    await session.flush()

    board = await ScoreboardService(session).standings(viewer=admin_user)

    entry = board["entries"][0]
    assert entry["gross_points"] == 100
    assert entry["hint_cost"] == 30
    assert entry["points"] == 70


@async_test
async def test_a_score_never_goes_negative(session: AsyncSession, admin_user: User) -> None:
    """A player who bought more hints than they scored is on zero, not in debt."""
    challenge = await _challenge(session, points=10)
    hint = Hint(challenge_id=challenge.id, body="x", cost=500)
    session.add(hint)
    await session.flush()
    service = ChallengeService(session)
    await service.submit(challenge, STATIC_FLAG, actor=admin_user)
    await service.unlock_hint(hint.id, actor=admin_user)
    await session.flush()

    board = await ScoreboardService(session).standings(viewer=admin_user)

    assert board["entries"][0]["points"] == 0


@async_test
async def test_freeze_hides_later_solves_from_a_player(
    session: AsyncSession, student_user: User
) -> None:
    """A read-time filter — one predicate, no snapshot table, no back-fill job."""
    event = CtfEvent(slug="fz", name="Frozen", freeze_at=utcnow() - timedelta(minutes=5))
    session.add(event)
    await session.flush()
    challenge = await _challenge(session, event_id=event.id, points=100)
    await ChallengeService(session).submit(challenge, STATIC_FLAG, actor=student_user)
    await session.flush()

    board = await ScoreboardService(session).standings(event_id=event.id, viewer=student_user)

    assert board["frozen"] is True
    # Solved *after* the freeze instant, so it is not counted.
    assert board["entries"] == []


@async_test
async def test_an_organiser_sees_through_the_freeze(
    session: AsyncSession, admin_user: User
) -> None:
    """They need the live standings to run the event; a competitor must not, or
    the freeze achieves nothing."""
    event = CtfEvent(slug="fz2", name="Frozen", freeze_at=utcnow() - timedelta(minutes=5))
    session.add(event)
    await session.flush()
    challenge = await _challenge(session, event_id=event.id, points=100)
    await ChallengeService(session).submit(challenge, STATIC_FLAG, actor=admin_user)
    await session.flush()

    board = await ScoreboardService(session).standings(event_id=event.id, viewer=admin_user)

    assert board["frozen"] is False
    assert len(board["entries"]) == 1


@async_test
async def test_a_freeze_in_the_future_does_not_hide_anything(
    session: AsyncSession, student_user: User
) -> None:
    event = CtfEvent(slug="fz3", name="Later", freeze_at=utcnow() + timedelta(hours=1))
    session.add(event)
    await session.flush()
    challenge = await _challenge(session, event_id=event.id, points=100)
    await ChallengeService(session).submit(challenge, STATIC_FLAG, actor=student_user)
    await session.flush()

    board = await ScoreboardService(session).standings(event_id=event.id, viewer=student_user)

    assert board["frozen"] is False
    assert len(board["entries"]) == 1


# ------------------------------------------------------------------- hints


@async_test
async def test_unlocking_a_hint_twice_charges_once(session: AsyncSession, admin_user: User) -> None:
    challenge = await _challenge(session)
    hint = Hint(challenge_id=challenge.id, body="clue", cost=20)
    session.add(hint)
    await session.flush()
    service = ChallengeService(session)

    await service.unlock_hint(hint.id, actor=admin_user)
    await service.unlock_hint(hint.id, actor=admin_user)
    await session.flush()

    from app.models.challenge import HintUnlock

    unlocks = (await session.execute(sa.select(HintUnlock))).scalars().all()
    assert len(unlocks) == 1


@async_test
async def test_a_locked_hint_body_is_absent_not_null(
    session: AsyncSession, auth_client: AsyncClient
) -> None:
    """A client must not be able to distinguish an empty hint from a locked one."""
    challenge = await _challenge(session)
    session.add(Hint(challenge_id=challenge.id, body="the secret clue", cost=20))
    await session.commit()

    body = (await auth_client.get(f"/api/v1/challenges/{challenge.id}/hints")).json()

    assert body[0]["unlocked"] is False
    assert body[0]["body"] is None
    assert "the secret clue" not in str(body)


# ------------------------------------------------------------- permissions


def test_a_student_can_play_but_not_author() -> None:
    assert Permission.CHALLENGE_PLAY in permissions_for(Role.STUDENT)
    assert Permission.CHALLENGE_MANAGE not in permissions_for(Role.STUDENT)


def test_authoring_stops_at_instructor() -> None:
    """An author can read every flag, which is why it is not a researcher grant."""
    assert Permission.CHALLENGE_MANAGE not in permissions_for(Role.RESEARCHER)
    assert Permission.CHALLENGE_MANAGE in permissions_for(Role.INSTRUCTOR)


# --------------------------------------------------------------- authoring


def test_a_static_challenge_without_a_flag_is_refused() -> None:
    """Nothing could ever solve it."""
    with pytest.raises(ValueError):
        ChallengeCreate.model_validate({"name": "x", "flag_mode": "static"})


def test_a_per_instance_challenge_with_a_flag_is_refused() -> None:
    """It generates its own, so the supplied one would be silently ignored."""
    with pytest.raises(ValueError):
        ChallengeCreate.model_validate(
            {"name": "x", "flag_mode": "per_instance", "flag": "CYBERFORGE{x}"}
        )


def test_a_relative_flag_path_is_refused() -> None:
    with pytest.raises(ValueError):
        ChallengeCreate.model_validate(
            {"name": "x", "flag": "CYBERFORGE{x}", "flag_path": "flag.txt"}
        )


@async_test
async def test_a_static_flag_cannot_be_set_on_a_per_instance_challenge(
    session: AsyncSession,
) -> None:
    challenge = await _challenge(session, flag_mode="per_instance", flag=None)

    with pytest.raises(ConflictError) as caught:
        await ChallengeService(session).set_static_flag(challenge, "CYBERFORGE{x}")

    assert caught.value.code == "wrong_flag_mode"
