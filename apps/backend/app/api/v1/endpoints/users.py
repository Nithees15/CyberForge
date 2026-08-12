# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""User administration endpoints."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, status

from app.api.deps import (
    AuthServiceDep,
    CurrentUser,
    Pagination,
    RequestCtx,
    UserServiceDep,
    require,
)
from app.core.permissions import Permission
from app.schemas.common import MessageResponse, PageResponse
from app.schemas.user import (
    AdminPasswordResetRequest,
    ApiKeyCreate,
    ApiKeyCreatedResponse,
    ApiKeyResponse,
    UserCreate,
    UserDetailResponse,
    UserProfileUpdate,
    UserResponse,
    UserStatsResponse,
    UserUpdate,
)

router = APIRouter(prefix="/users", tags=["Users"])


def _user_dict(user: Any) -> dict[str, Any]:
    return {**user.to_dict(), "id": str(user.id)}


# ------------------------------------------------------------------- self


@router.get("/me", response_model=UserDetailResponse, summary="Your own profile")
async def get_me(user: CurrentUser, users: UserServiceDep) -> UserDetailResponse:
    return UserDetailResponse.model_validate({**_user_dict(user), **await users.detail(user)})


@router.patch(
    "/me",
    response_model=UserResponse,
    summary="Update your profile",
    description=(
        "Self-service profile update. Deliberately cannot change `role`, `is_active` or "
        "`is_superuser` — those require the admin endpoint, so this route can never be used "
        "for privilege escalation."
    ),
)
async def update_me(
    payload: UserProfileUpdate, user: CurrentUser, users: UserServiceDep
) -> UserResponse:
    updated = await users.update_profile(user, payload)
    return UserResponse.model_validate(_user_dict(updated))


@router.get("/me/api-keys", response_model=list[ApiKeyResponse], summary="List your API keys")
async def list_api_keys(user: CurrentUser, users: UserServiceDep) -> list[ApiKeyResponse]:
    keys = await users.api_keys.list_for_user(user.id)
    return [ApiKeyResponse.model_validate({**k.to_dict(), "id": str(k.id)}) for k in keys]


@router.post(
    "/me/api-keys",
    response_model=ApiKeyCreatedResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create an API key",
    description="The full key is returned **once**. Only its prefix and a digest are stored.",
)
async def create_api_key(
    payload: ApiKeyCreate, user: CurrentUser, users: UserServiceDep
) -> ApiKeyCreatedResponse:
    api_key, secret = await users.create_api_key(user, payload)
    return ApiKeyCreatedResponse.model_validate(
        {**api_key.to_dict(), "id": str(api_key.id), "key": secret}
    )


@router.delete("/me/api-keys/{key_id}", response_model=MessageResponse, summary="Revoke an API key")
async def revoke_api_key(
    key_id: uuid.UUID, user: CurrentUser, users: UserServiceDep
) -> MessageResponse:
    await users.revoke_api_key(user, key_id)
    return MessageResponse(message="API key revoked")


# ------------------------------------------------------------ administration


@router.get(
    "",
    response_model=PageResponse[UserResponse],
    summary="List users",
)
async def list_users(
    users: UserServiceDep,
    params: Pagination,
    _: Annotated[Any, Depends(require(Permission.USER_READ))],
    role: str | None = None,
    is_active: bool | None = None,
    include_deleted: bool = False,
) -> PageResponse[UserResponse]:
    page = await users.list_users(
        params, role=role, is_active=is_active, include_deleted=include_deleted
    )
    return PageResponse.from_page(
        page, [UserResponse.model_validate(_user_dict(u)) for u in page.items]
    )


@router.get("/stats", response_model=UserStatsResponse, summary="User statistics")
async def user_stats(
    users: UserServiceDep,
    _: Annotated[Any, Depends(require(Permission.USER_READ))],
) -> UserStatsResponse:
    return UserStatsResponse.model_validate(await users.stats())


@router.post(
    "",
    response_model=UserDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a user",
    description=(
        "Administrator-created accounts are pre-verified. Assigning the `administrator` role "
        "or `is_superuser` requires the caller to already hold those privileges."
    ),
)
async def create_user(
    payload: UserCreate,
    users: UserServiceDep,
    request_ctx: RequestCtx,
    actor: Annotated[Any, Depends(require(Permission.USER_WRITE))],
) -> UserDetailResponse:
    user = await users.create(payload, actor=actor, request=request_ctx)
    return UserDetailResponse.model_validate({**_user_dict(user), **await users.detail(user)})


@router.get("/{user_id}", response_model=UserDetailResponse, summary="Get a user")
async def get_user(
    user_id: uuid.UUID,
    users: UserServiceDep,
    _: Annotated[Any, Depends(require(Permission.USER_READ))],
) -> UserDetailResponse:
    user = await users.get(user_id)
    return UserDetailResponse.model_validate({**_user_dict(user), **await users.detail(user)})


@router.patch(
    "/{user_id}",
    response_model=UserDetailResponse,
    summary="Update a user",
    description=(
        "Changing a user's role revokes their refresh tokens, bounding the window in which "
        "an already-issued access token still carries the old permissions."
    ),
)
async def update_user(
    user_id: uuid.UUID,
    payload: UserUpdate,
    users: UserServiceDep,
    request_ctx: RequestCtx,
    actor: Annotated[Any, Depends(require(Permission.USER_WRITE))],
) -> UserDetailResponse:
    target = await users.get(user_id)
    updated = await users.update(target, payload, actor=actor, request=request_ctx)
    return UserDetailResponse.model_validate({**_user_dict(updated), **await users.detail(updated)})


@router.delete(
    "/{user_id}",
    response_model=MessageResponse,
    summary="Delete a user",
    description="Refuses to remove the last administrator, or your own account.",
)
async def delete_user(
    user_id: uuid.UUID,
    users: UserServiceDep,
    request_ctx: RequestCtx,
    actor: Annotated[Any, Depends(require(Permission.USER_DELETE))],
    hard: bool = False,
) -> MessageResponse:
    target = await users.get(user_id)
    await users.delete(target, actor=actor, hard=hard, request=request_ctx)
    return MessageResponse(message="User deleted")


@router.post("/{user_id}/restore", response_model=UserResponse, summary="Restore a deleted user")
async def restore_user(
    user_id: uuid.UUID,
    users: UserServiceDep,
    request_ctx: RequestCtx,
    actor: Annotated[Any, Depends(require(Permission.USER_WRITE))],
) -> UserResponse:
    target = await users.get(user_id, include_deleted=True)
    restored = await users.restore(target, actor=actor, request=request_ctx)
    return UserResponse.model_validate(_user_dict(restored))


@router.post("/{user_id}/unlock", response_model=UserResponse, summary="Unlock a locked account")
async def unlock_user(
    user_id: uuid.UUID,
    users: UserServiceDep,
    request_ctx: RequestCtx,
    actor: Annotated[Any, Depends(require(Permission.USER_WRITE))],
) -> UserResponse:
    target = await users.get(user_id)
    unlocked = await users.unlock(target, actor=actor, request=request_ctx)
    return UserResponse.model_validate(_user_dict(unlocked))


@router.post(
    "/{user_id}/reset-password",
    response_model=MessageResponse,
    summary="Reset a user's password",
    description=(
        "Revokes the target's sessions by default — a reset that leaves old "
        "tokens valid is not a reset."
    ),
)
async def reset_password(
    user_id: uuid.UUID,
    payload: AdminPasswordResetRequest,
    users: UserServiceDep,
    auth: AuthServiceDep,
    request_ctx: RequestCtx,
    actor: Annotated[Any, Depends(require(Permission.USER_WRITE))],
) -> MessageResponse:
    target = await users.get(user_id)
    revoked = await auth.reset_password(
        target,
        payload.new_password,
        actor=actor,
        revoke_sessions=payload.revoke_sessions,
        request=request_ctx,
    )
    return MessageResponse(message="Password reset", detail=f"{revoked} session(s) revoked")
