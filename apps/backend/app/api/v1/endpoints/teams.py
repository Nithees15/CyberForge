# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Teams: shared ownership and a shared resource budget."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

import sqlalchemy as sa
from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import DbSession, RequestCtx, require
from app.core.errors import AlreadyExistsError, ConflictError, NotFoundError
from app.core.permissions import Permission
from app.db.base import utcnow
from app.models.identity import Team, TeamMember
from app.models.user import User
from app.schemas.common import MessageResponse, slugify
from app.schemas.enterprise import (
    TeamCreate,
    TeamMemberAdd,
    TeamMemberResponse,
    TeamResponse,
    TeamUpdate,
)
from app.services.audit_service import AuditService

router = APIRouter(prefix="/teams", tags=["Teams"])


def _team_dict(team: Team) -> dict[str, Any]:
    return {
        "id": str(team.id),
        "slug": team.slug,
        "name": team.name,
        "description": team.description,
        "color": team.color,
        "max_labs": team.max_labs,
        "max_running_labs": team.max_running_labs,
        "max_memory_mb": team.max_memory_mb,
        "max_storage_mb": team.max_storage_mb,
        "member_count": len(team.members),
        "created_at": team.created_at,
    }


async def _load_team(session: AsyncSession, team_id: uuid.UUID) -> Team:
    team = await session.get(Team, team_id)
    if team is None or team.deleted_at is not None:
        raise NotFoundError("Team", team_id)
    return team


@router.get("", response_model=list[TeamResponse], summary="List teams")
async def list_teams(
    session: DbSession,
    _: Annotated[Any, Depends(require(Permission.TEAM_READ))],
) -> list[TeamResponse]:
    result = await session.execute(
        sa.select(Team).where(Team.deleted_at.is_(None)).order_by(Team.name)
    )
    return [TeamResponse.model_validate(_team_dict(t)) for t in result.unique().scalars().all()]


@router.post(
    "",
    response_model=TeamResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a team",
    description=(
        "Team quota fields left null inherit the global defaults. A team quota applies to "
        "each member individually, not to the team as a pool — a shared pool would let one "
        "member starve the rest."
    ),
)
async def create_team(
    payload: TeamCreate,
    session: DbSession,
    request_ctx: RequestCtx,
    actor: Annotated[Any, Depends(require(Permission.TEAM_MANAGE))],
) -> TeamResponse:
    slug = slugify(payload.slug or payload.name)
    existing = await session.execute(sa.select(Team).where(Team.slug == slug))
    if existing.unique().scalar_one_or_none() is not None:
        raise AlreadyExistsError("Team", "slug", slug)

    team = Team(
        slug=slug,
        name=payload.name,
        description=payload.description,
        color=payload.color,
        max_labs=payload.max_labs,
        max_running_labs=payload.max_running_labs,
        max_memory_mb=payload.max_memory_mb,
        max_storage_mb=payload.max_storage_mb,
        created_by_id=actor.id,
        # Initialised explicitly: a freshly constructed object has no loaded
        # collection, so serialising it would trigger a lazy load outside the
        # async context.
        members=[],
    )
    session.add(team)
    await session.flush()

    await AuditService(session).record(
        "team.created",
        actor=actor,
        resource_type="team",
        resource_id=team.id,
        resource_label=team.name,
        message=f"Team '{team.name}' created",
        request=request_ctx,
    )
    return TeamResponse.model_validate(_team_dict(team))


@router.get("/{team_id}", response_model=TeamResponse, summary="Get a team")
async def get_team(
    team_id: uuid.UUID,
    session: DbSession,
    _: Annotated[Any, Depends(require(Permission.TEAM_READ))],
) -> TeamResponse:
    return TeamResponse.model_validate(_team_dict(await _load_team(session, team_id)))


@router.patch("/{team_id}", response_model=TeamResponse, summary="Update a team")
async def update_team(
    team_id: uuid.UUID,
    payload: TeamUpdate,
    session: DbSession,
    _: Annotated[Any, Depends(require(Permission.TEAM_MANAGE))],
) -> TeamResponse:
    team = await _load_team(session, team_id)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(team, field, value)
    await session.flush()
    return TeamResponse.model_validate(_team_dict(team))


@router.delete("/{team_id}", response_model=MessageResponse, summary="Delete a team")
async def delete_team(
    team_id: uuid.UUID,
    session: DbSession,
    request_ctx: RequestCtx,
    actor: Annotated[Any, Depends(require(Permission.TEAM_MANAGE))],
) -> MessageResponse:
    team = await _load_team(session, team_id)
    team.deleted_at = utcnow()
    # Membership rows go with it: leaving them behind would silently keep
    # applying the deleted team's quota to its former members.
    await session.execute(sa.delete(TeamMember).where(TeamMember.team_id == team.id))
    await session.flush()

    await AuditService(session).record(
        "team.deleted",
        actor=actor,
        resource_type="team",
        resource_id=team.id,
        resource_label=team.name,
        message=f"Team '{team.name}' deleted; members revert to the global quota",
        request=request_ctx,
    )
    return MessageResponse(message=f"Team '{team.name}' deleted")


@router.get(
    "/{team_id}/members",
    response_model=list[TeamMemberResponse],
    summary="List team members",
)
async def list_members(
    team_id: uuid.UUID,
    session: DbSession,
    _: Annotated[Any, Depends(require(Permission.TEAM_READ))],
) -> list[TeamMemberResponse]:
    await _load_team(session, team_id)
    result = await session.execute(
        sa.select(TeamMember, User)
        .join(User, User.id == TeamMember.user_id)
        .where(TeamMember.team_id == team_id)
        .order_by(TeamMember.created_at)
    )
    return [
        TeamMemberResponse(
            user_id=str(member.user_id),
            username=user.username,
            full_name=user.full_name,
            team_role=member.team_role,
            created_at=member.created_at,
        )
        for member, user in result.unique().all()
    ]


@router.post(
    "/{team_id}/members",
    response_model=TeamMemberResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add a member",
)
async def add_member(
    team_id: uuid.UUID,
    payload: TeamMemberAdd,
    session: DbSession,
    _: Annotated[Any, Depends(require(Permission.TEAM_MANAGE))],
) -> TeamMemberResponse:
    team = await _load_team(session, team_id)
    user = await session.get(User, uuid.UUID(payload.user_id))
    if user is None:
        raise NotFoundError("User", payload.user_id)

    existing = await session.get(TeamMember, {"team_id": team.id, "user_id": user.id})
    if existing is not None:
        raise ConflictError(f"{user.username} is already a member of '{team.name}'")

    member = TeamMember(team_id=team.id, user_id=user.id, team_role=payload.team_role)
    session.add(member)
    await session.flush()
    return TeamMemberResponse(
        user_id=str(user.id),
        username=user.username,
        full_name=user.full_name,
        team_role=member.team_role,
        created_at=member.created_at,
    )


@router.delete(
    "/{team_id}/members/{user_id}",
    response_model=MessageResponse,
    summary="Remove a member",
)
async def remove_member(
    team_id: uuid.UUID,
    user_id: uuid.UUID,
    session: DbSession,
    _: Annotated[Any, Depends(require(Permission.TEAM_MANAGE))],
) -> MessageResponse:
    team = await _load_team(session, team_id)
    result = await session.execute(
        sa.delete(TeamMember).where(TeamMember.team_id == team.id, TeamMember.user_id == user_id)
    )
    if not getattr(result, "rowcount", 0):
        raise NotFoundError("Team membership", user_id)
    return MessageResponse(message="Member removed")
