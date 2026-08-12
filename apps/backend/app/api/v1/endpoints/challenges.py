# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Challenges, submissions and the scoreboard.

The serialisers here are the last line of defence for the one invariant that
matters: **no response on any of these routes contains a flag** (ADR-0060).
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Query, status

from app.api.deps import DbSession, RequestCtx, require
from app.core.errors import ConflictError, NotFoundError
from app.core.permissions import Permission
from app.db.base import utcnow
from app.models.challenge import Challenge, ChallengeInstance, CtfEvent, Hint
from app.models.enums import AuditAction
from app.schemas.challenge import (
    ChallengeCreate,
    ChallengeResponse,
    ChallengeStatEntry,
    ChallengeUpdate,
    CtfEventCreate,
    CtfEventResponse,
    HintResponse,
    ScoreboardResponse,
    SubmissionRequest,
    SubmissionResponse,
)
from app.schemas.common import MessageResponse, slugify
from app.services.challenge_service import ChallengeService
from app.services.scoreboard_service import ScoreboardService

router = APIRouter(prefix="/challenges", tags=["Challenges"])


def _event_status(event: CtfEvent) -> str:
    """Derived so a client does not have to compare clocks itself."""
    now = utcnow()
    if event.starts_at and now < event.starts_at:
        return "upcoming"
    if event.ends_at and now > event.ends_at:
        return "ended"
    if event.freeze_at and now >= event.freeze_at:
        return "frozen"
    return "running"


# ------------------------------------------------------------------- playing


@router.get("", response_model=list[ChallengeResponse], summary="List challenges")
async def list_challenges(
    session: DbSession,
    user: Annotated[Any, Depends(require(Permission.CHALLENGE_PLAY))],
    event_id: uuid.UUID | None = None,
) -> list[ChallengeResponse]:
    service = ChallengeService(session)
    challenges = await service.list_visible(actor=user, event_id=event_id)

    # This viewer's own progress, in one query rather than one per challenge.
    instances = {
        row.challenge_id: row
        for row in (
            await session.execute(
                sa.select(ChallengeInstance).where(ChallengeInstance.user_id == user.id)
            )
        )
        .scalars()
        .all()
    }
    solve_counts: dict[uuid.UUID, int] = {
        challenge_id: int(count)
        for challenge_id, count in (
            await session.execute(
                sa.select(ChallengeInstance.challenge_id, sa.func.count())
                .where(ChallengeInstance.solved_at.is_not(None))
                .group_by(ChallengeInstance.challenge_id)
            )
        ).all()
    }

    out: list[ChallengeResponse] = []
    for challenge in challenges:
        mine = instances.get(challenge.id)
        out.append(
            ChallengeResponse.model_validate(
                {
                    "id": str(challenge.id),
                    "slug": challenge.slug,
                    "name": challenge.name,
                    "description": challenge.description,
                    "category": challenge.category,
                    "difficulty": challenge.difficulty,
                    "points": challenge.points,
                    "current_points": await service.current_points(challenge),
                    "flag_mode": challenge.flag_mode,
                    "max_attempts": challenge.max_attempts,
                    "is_published": challenge.is_published,
                    "event_id": str(challenge.event_id) if challenge.event_id else None,
                    "solves": solve_counts.get(challenge.id, 0),
                    "solved": bool(mine and mine.is_solved),
                    "attempts_used": mine.attempts if mine else 0,
                    "created_at": challenge.created_at,
                }
            )
        )
    return out


@router.post(
    "/{challenge_id}/submit",
    response_model=SubmissionResponse,
    summary="Submit an answer",
    description=(
        "Grades one attempt.\n\n"
        "The submitted value is **never stored, logged or audited** — only a "
        "hash, plus whether it was correct and which attempt it was. A near-miss "
        "typo followed by the right answer would otherwise put the flag in the "
        "audit record (ADR-0061).\n\n"
        "The response says correct or not, and nothing about *how* close a wrong "
        "answer was: 'nearly' is a side channel."
    ),
)
async def submit_answer(
    challenge_id: uuid.UUID,
    payload: SubmissionRequest,
    session: DbSession,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.CHALLENGE_PLAY))],
) -> SubmissionResponse:
    service = ChallengeService(session)
    challenge = await service.get(challenge_id)
    result = await service.submit(challenge, payload.answer, actor=user, request=request_ctx)
    return SubmissionResponse.model_validate(result)


@router.post(
    "/{challenge_id}/instance",
    response_model=dict,
    summary="Get or create this player's instance",
    description=(
        "Idempotent. A unique constraint on `(challenge, user)` means a double "
        "click cannot produce two instances with two different flags, which "
        "would leave one of them permanently unsolvable."
    ),
)
async def get_instance(
    challenge_id: uuid.UUID,
    session: DbSession,
    user: Annotated[Any, Depends(require(Permission.CHALLENGE_PLAY))],
) -> dict[str, Any]:
    service = ChallengeService(session)
    challenge = await service.get(challenge_id)
    instance = await service.instance_for(challenge, actor=user)
    return {
        "id": str(instance.id),
        "challenge_id": str(challenge_id),
        "lab_id": str(instance.lab_id) if instance.lab_id else None,
        "attempts": instance.attempts,
        "solved": instance.is_solved,
        # No flag. Not even for a per-instance challenge, and especially not
        # then — the player is meant to find it inside their own lab.
    }


@router.get("/{challenge_id}/hints", response_model=list[HintResponse], summary="List hints")
async def list_hints(
    challenge_id: uuid.UUID,
    session: DbSession,
    user: Annotated[Any, Depends(require(Permission.CHALLENGE_PLAY))],
) -> list[HintResponse]:
    service = ChallengeService(session)
    await service.get(challenge_id)
    unlocked = await service.unlocked_hint_ids(user)

    hints = (
        (
            await session.execute(
                sa.select(Hint).where(Hint.challenge_id == challenge_id).order_by(Hint.position)
            )
        )
        .scalars()
        .all()
    )
    return [
        HintResponse.model_validate(
            {
                "id": str(hint.id),
                "cost": hint.cost,
                "position": hint.position,
                # Omitted entirely until bought, so a client cannot tell an
                # empty hint from a locked one.
                **({"body": hint.body} if hint.id in unlocked else {}),
                "unlocked": hint.id in unlocked,
            }
        )
        for hint in hints
    ]


@router.post("/hints/{hint_id}/unlock", response_model=HintResponse, summary="Unlock a hint")
async def unlock_hint(
    hint_id: uuid.UUID,
    session: DbSession,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.CHALLENGE_PLAY))],
) -> HintResponse:
    hint = await ChallengeService(session).unlock_hint(hint_id, actor=user, request=request_ctx)
    return HintResponse.model_validate(
        {
            "id": str(hint.id),
            "cost": hint.cost,
            "position": hint.position,
            "body": hint.body,
            "unlocked": True,
        }
    )


# --------------------------------------------------------------- scoreboard


@router.get("/scoreboard", response_model=ScoreboardResponse, summary="The scoreboard")
async def scoreboard(
    session: DbSession,
    user: Annotated[Any, Depends(require(Permission.CHALLENGE_PLAY))],
    event_id: uuid.UUID | None = None,
    limit: int = Query(100, ge=1, le=500),
) -> ScoreboardResponse:
    return ScoreboardResponse.model_validate(
        await ScoreboardService(session).standings(event_id=event_id, viewer=user, limit=limit)
    )


@router.get(
    "/stats",
    response_model=list[ChallengeStatEntry],
    summary="Solve counts and current values",
)
async def challenge_stats(
    session: DbSession,
    _: Annotated[Any, Depends(require(Permission.CHALLENGE_PLAY))],
    event_id: uuid.UUID | None = None,
) -> list[ChallengeStatEntry]:
    return [
        ChallengeStatEntry.model_validate(row)
        for row in await ScoreboardService(session).challenge_stats(event_id=event_id)
    ]


# ---------------------------------------------------------------- authoring


@router.post(
    "",
    response_model=ChallengeResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a challenge",
)
async def create_challenge(
    payload: ChallengeCreate,
    session: DbSession,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.CHALLENGE_MANAGE))],
) -> ChallengeResponse:
    service = ChallengeService(session)
    slug = slugify(payload.slug or payload.name)
    if await service.get_by_slug(slug):
        raise ConflictError(f"A challenge with slug '{slug}' already exists", code="already_exists")

    challenge = Challenge(
        slug=slug,
        name=payload.name,
        description=payload.description,
        category=payload.category,
        difficulty=payload.difficulty,
        points=payload.points,
        minimum_points=payload.minimum_points,
        template_id=uuid.UUID(payload.template_id) if payload.template_id else None,
        event_id=uuid.UUID(payload.event_id) if payload.event_id else None,
        flag_mode=payload.flag_mode,
        flag_delivery=payload.flag_delivery,
        flag_path=payload.flag_path,
        flag_case_insensitive=payload.flag_case_insensitive,
        max_attempts=payload.max_attempts,
        prerequisite_ids=payload.prerequisite_ids,
        author_id=user.id,
    )
    session.add(challenge)
    await session.flush()

    if payload.flag:
        await service.set_static_flag(challenge, payload.flag)

    await service.events.emit(
        action=AuditAction.CHALLENGE_CREATED,
        verb="created challenge",
        summary=f"{user.display_name} created challenge '{challenge.name}'",
        actor=user,
        resource_type="challenge",
        resource_id=challenge.id,
        resource_label=challenge.name,
        icon="flag",
        # The flag is deliberately absent from the context, as it is from every
        # other record this service writes.
        context={"category": challenge.category, "flag_mode": challenge.flag_mode},
        request=request_ctx,
    )

    return ChallengeResponse.model_validate(
        {
            "id": str(challenge.id),
            "slug": challenge.slug,
            "name": challenge.name,
            "description": challenge.description,
            "category": challenge.category,
            "difficulty": challenge.difficulty,
            "points": challenge.points,
            "current_points": challenge.points,
            "flag_mode": challenge.flag_mode,
            "max_attempts": challenge.max_attempts,
            "is_published": challenge.is_published,
            "event_id": str(challenge.event_id) if challenge.event_id else None,
            "created_at": challenge.created_at,
        }
    )


@router.patch("/{challenge_id}", response_model=MessageResponse, summary="Update a challenge")
async def update_challenge(
    challenge_id: uuid.UUID,
    payload: ChallengeUpdate,
    session: DbSession,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.CHALLENGE_MANAGE))],
) -> MessageResponse:
    service = ChallengeService(session)
    challenge = await service.get(challenge_id)

    data = payload.model_dump(exclude_unset=True)
    flag = data.pop("flag", None)
    for field, value in data.items():
        setattr(challenge, field, value)
    if flag:
        await service.set_static_flag(challenge, flag)

    await session.flush()
    return MessageResponse(message="Challenge updated")


@router.post("/events", response_model=CtfEventResponse, status_code=status.HTTP_201_CREATED)
async def create_event(
    payload: CtfEventCreate,
    session: DbSession,
    user: Annotated[Any, Depends(require(Permission.CHALLENGE_MANAGE))],
) -> CtfEventResponse:
    event = CtfEvent(
        slug=slugify(payload.slug or payload.name),
        name=payload.name,
        description=payload.description,
        starts_at=payload.starts_at,
        ends_at=payload.ends_at,
        freeze_at=payload.freeze_at,
        scoring_mode=payload.scoring_mode,
        scoreboard_mode=payload.scoreboard_mode,
    )
    session.add(event)
    await session.flush()
    return CtfEventResponse.model_validate({**_event_dict(event)})


@router.get("/events", response_model=list[CtfEventResponse], summary="List events")
async def list_events(
    session: DbSession,
    _: Annotated[Any, Depends(require(Permission.CHALLENGE_PLAY))],
) -> list[CtfEventResponse]:
    rows = (
        (await session.execute(sa.select(CtfEvent).where(CtfEvent.deleted_at.is_(None))))
        .scalars()
        .all()
    )
    return [CtfEventResponse.model_validate(_event_dict(event)) for event in rows]


@router.get(
    "/{challenge_id}/instances/{instance_id}/flag",
    response_model=dict,
    summary="Reveal a per-instance flag",
    description=(
        "The **only** route in the platform that returns a flag, and it needs "
        "`challenge:manage`. It exists so an instructor can see what a player "
        "was supposed to find without solving it themselves (ADR-0060)."
    ),
)
async def reveal_flag(
    challenge_id: uuid.UUID,
    instance_id: uuid.UUID,
    session: DbSession,
    _: Annotated[Any, Depends(require(Permission.CHALLENGE_MANAGE))],
) -> dict[str, Any]:
    service = ChallengeService(session)
    instance = await session.get(ChallengeInstance, instance_id)
    if instance is None or instance.challenge_id != challenge_id:
        raise NotFoundError("Challenge instance", instance_id)
    return {"instance_id": str(instance_id), "flag": service.decrypt_flag(instance)}


def _event_dict(event: CtfEvent) -> dict[str, Any]:
    return {
        "id": str(event.id),
        "slug": event.slug,
        "name": event.name,
        "description": event.description,
        "starts_at": event.starts_at,
        "ends_at": event.ends_at,
        "freeze_at": event.freeze_at,
        "scoring_mode": event.scoring_mode,
        "scoreboard_mode": event.scoreboard_mode,
        "is_published": event.is_published,
        "status": _event_status(event),
        "created_at": event.created_at,
    }
