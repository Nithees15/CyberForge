# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Administrative surface: quotas, custom roles, session policy and audit integrity."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

import sqlalchemy as sa
from fastapi import APIRouter, Depends, status

from app.api.deps import (
    AuditServiceDep,
    CurrentUser,
    DbSession,
    QuotaServiceDep,
    RequestCtx,
    SettingsDep,
    require,
)
from app.core.errors import AlreadyExistsError, ConflictError, NotFoundError
from app.core.permissions import Permission
from app.db.base import utcnow
from app.models.identity import CustomRole, UserRoleAssignment
from app.models.user import User
from app.schemas.common import MessageResponse, slugify
from app.schemas.enterprise import (
    AuditChainVerification,
    CustomRoleCreate,
    CustomRoleResponse,
    CustomRoleUpdate,
    QuotaResponse,
    RoleGrantRequest,
    SessionPolicyResponse,
    UserQuotaUpdate,
)
from app.services.audit_service import AuditService

router = APIRouter(tags=["Administration"])


def _role_dict(role: CustomRole) -> dict[str, Any]:
    return {
        "id": str(role.id),
        "slug": role.slug,
        "name": role.name,
        "description": role.description,
        "permissions": list(role.permissions or []),
        "inherits_role": role.inherits_role,
        "is_system": role.is_system,
        "created_at": role.created_at,
    }


def _validate_permissions(names: list[str]) -> list[str]:
    """Reject unknown permission strings at write time.

    Resolution tolerates unknown names so removing a permission from the code
    cannot break sign-in — but accepting a typo silently at creation time would
    produce a role that quietly grants nothing.
    """
    known = {p.value for p in Permission}
    unknown = sorted(set(names) - known)
    if unknown:
        raise ConflictError(
            f"Unknown permission(s): {', '.join(unknown)}",
            code="unknown_permission",
            extra={"unknown": unknown, "known_count": len(known)},
        )
    return sorted(set(names))


# ------------------------------------------------------------------- quotas


@router.get(
    "/quotas/me",
    response_model=QuotaResponse,
    summary="Your effective quota and usage",
    description=(
        "Limits resolve user override → team → global default; `source` says which scope "
        "each limit came from. A limit of `0` means unlimited."
    ),
)
async def my_quota(user: CurrentUser, quotas: QuotaServiceDep) -> QuotaResponse:
    resolved = await quotas.resolve(user)
    usage = await quotas.usage(user)
    return QuotaResponse(
        max_labs=resolved.max_labs,
        max_running_labs=resolved.max_running_labs,
        max_memory_mb=resolved.max_memory_mb,
        max_storage_mb=resolved.max_storage_mb,
        source=resolved.source,
        used_labs=usage.labs,
        used_running_labs=usage.running_labs,
        used_memory_mb=usage.memory_mb,
        used_storage_mb=usage.storage_mb,
    )


@router.get(
    "/quotas/users/{user_id}",
    response_model=QuotaResponse,
    summary="Another user's quota and usage",
)
async def user_quota(
    user_id: uuid.UUID,
    session: DbSession,
    quotas: QuotaServiceDep,
    _: Annotated[Any, Depends(require(Permission.USER_READ))],
) -> QuotaResponse:
    target = await session.get(User, user_id)
    if target is None:
        raise NotFoundError("User", user_id)
    resolved = await quotas.resolve(target)
    usage = await quotas.usage(target)
    return QuotaResponse(
        max_labs=resolved.max_labs,
        max_running_labs=resolved.max_running_labs,
        max_memory_mb=resolved.max_memory_mb,
        max_storage_mb=resolved.max_storage_mb,
        source=resolved.source,
        used_labs=usage.labs,
        used_running_labs=usage.running_labs,
        used_memory_mb=usage.memory_mb,
        used_storage_mb=usage.storage_mb,
    )


@router.put(
    "/quotas/users/{user_id}",
    response_model=QuotaResponse,
    summary="Set a per-user quota override",
    description=(
        "Setting a field to `null` clears the override, so the user re-inherits their team "
        "quota and then the global default. Setting `0` means unlimited."
    ),
)
async def set_user_quota(
    user_id: uuid.UUID,
    payload: UserQuotaUpdate,
    session: DbSession,
    quotas: QuotaServiceDep,
    request_ctx: RequestCtx,
    actor: Annotated[Any, Depends(require(Permission.USER_WRITE))],
) -> QuotaResponse:
    target = await session.get(User, user_id)
    if target is None:
        raise NotFoundError("User", user_id)

    changes = payload.model_dump(exclude_unset=True)
    for field, value in changes.items():
        setattr(target, field, value)
    await session.flush()

    await AuditService(session).record(
        "user.quota_changed",
        actor=actor,
        resource_type="user",
        resource_id=target.id,
        resource_label=target.username,
        message=f"Quota override updated: {changes}",
        context=changes,
        request=request_ctx,
    )

    resolved = await quotas.resolve(target)
    usage = await quotas.usage(target)
    return QuotaResponse(
        max_labs=resolved.max_labs,
        max_running_labs=resolved.max_running_labs,
        max_memory_mb=resolved.max_memory_mb,
        max_storage_mb=resolved.max_storage_mb,
        source=resolved.source,
        used_labs=usage.labs,
        used_running_labs=usage.running_labs,
        used_memory_mb=usage.memory_mb,
        used_storage_mb=usage.storage_mb,
    )


# -------------------------------------------------------------- custom roles


@router.get("/roles/custom", response_model=list[CustomRoleResponse], summary="List custom roles")
async def list_custom_roles(
    session: DbSession,
    _: Annotated[Any, Depends(require(Permission.ROLE_MANAGE))],
) -> list[CustomRoleResponse]:
    result = await session.execute(
        sa.select(CustomRole).where(CustomRole.deleted_at.is_(None)).order_by(CustomRole.name)
    )
    return [
        CustomRoleResponse.model_validate(_role_dict(r)) for r in result.unique().scalars().all()
    ]


@router.post(
    "/roles/custom",
    response_model=CustomRoleResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a custom role",
    description=(
        "A custom role is **additive**: a user's effective permissions are the union of "
        "their built-in role and every custom role assigned to them. Custom roles can "
        "therefore grant, never revoke.\n\n"
        "The five built-in roles stay in code (ADR-0007) so the permission matrix is "
        "knowable without a database round-trip."
    ),
)
async def create_custom_role(
    payload: CustomRoleCreate,
    session: DbSession,
    actor: Annotated[Any, Depends(require(Permission.ROLE_MANAGE))],
) -> CustomRoleResponse:
    slug = slugify(payload.slug or payload.name, max_length=64)
    existing = await session.execute(sa.select(CustomRole).where(CustomRole.slug == slug))
    if existing.unique().scalar_one_or_none() is not None:
        raise AlreadyExistsError("Custom role", "slug", slug)

    role = CustomRole(
        slug=slug,
        name=payload.name,
        description=payload.description,
        permissions=_validate_permissions(payload.permissions),
        inherits_role=payload.inherits_role,
        created_by_id=actor.id,
    )
    session.add(role)
    await session.flush()
    return CustomRoleResponse.model_validate(_role_dict(role))


@router.patch(
    "/roles/custom/{role_id}", response_model=CustomRoleResponse, summary="Update a custom role"
)
async def update_custom_role(
    role_id: uuid.UUID,
    payload: CustomRoleUpdate,
    session: DbSession,
    _: Annotated[Any, Depends(require(Permission.ROLE_MANAGE))],
) -> CustomRoleResponse:
    role = await session.get(CustomRole, role_id)
    if role is None or role.deleted_at is not None:
        raise NotFoundError("Custom role", role_id)
    if role.is_system:
        raise ConflictError("System roles cannot be modified")

    data = payload.model_dump(exclude_unset=True)
    if "permissions" in data and data["permissions"] is not None:
        data["permissions"] = _validate_permissions(data["permissions"])
    for field, value in data.items():
        setattr(role, field, value)
    await session.flush()
    return CustomRoleResponse.model_validate(_role_dict(role))


@router.delete(
    "/roles/custom/{role_id}", response_model=MessageResponse, summary="Delete a custom role"
)
async def delete_custom_role(
    role_id: uuid.UUID,
    session: DbSession,
    _: Annotated[Any, Depends(require(Permission.ROLE_MANAGE))],
) -> MessageResponse:
    role = await session.get(CustomRole, role_id)
    if role is None or role.deleted_at is not None:
        raise NotFoundError("Custom role", role_id)
    if role.is_system:
        raise ConflictError("System roles cannot be deleted")

    role.deleted_at = utcnow()
    # Assignments are removed outright — a soft-deleted role must stop granting
    # permissions immediately, not at the next cleanup pass.
    await session.execute(
        sa.delete(UserRoleAssignment).where(UserRoleAssignment.role_id == role.id)
    )
    await session.flush()
    return MessageResponse(message=f"Custom role '{role.name}' deleted")


@router.post(
    "/users/{user_id}/roles",
    response_model=MessageResponse,
    summary="Grant a custom role",
    description=(
        "Supply `expires_at` for just-in-time elevation: the grant lapses on its own and "
        "the reason is recorded in the audit trail."
    ),
)
async def grant_role(
    user_id: uuid.UUID,
    payload: RoleGrantRequest,
    session: DbSession,
    quotas: QuotaServiceDep,
    request_ctx: RequestCtx,
    actor: Annotated[Any, Depends(require(Permission.ROLE_MANAGE))],
) -> MessageResponse:
    target = await session.get(User, user_id)
    if target is None:
        raise NotFoundError("User", user_id)

    role_id = uuid.UUID(payload.role_id)
    role = await session.get(CustomRole, role_id)
    if role is None or role.deleted_at is not None:
        raise NotFoundError("Custom role", payload.role_id)
    if payload.expires_at is not None and payload.expires_at <= utcnow():
        raise ConflictError("'expires_at' must be in the future")

    await quotas.grant_role(
        target,
        role_id,
        granted_by=actor,
        expires_at=payload.expires_at,
        reason=payload.reason,
    )
    await AuditService(session).record(
        "role.granted",
        actor=actor,
        resource_type="user",
        resource_id=target.id,
        resource_label=target.username,
        message=(
            f"Granted custom role '{role.name}'"
            + (f" until {payload.expires_at:%Y-%m-%d %H:%M UTC}" if payload.expires_at else "")
            + (f" — {payload.reason}" if payload.reason else "")
        ),
        context={"role": role.slug, "expires_at": payload.expires_at},
        request=request_ctx,
    )
    return MessageResponse(message=f"Granted '{role.name}' to {target.username}")


@router.delete(
    "/users/{user_id}/roles/{role_id}",
    response_model=MessageResponse,
    summary="Revoke a custom role",
)
async def revoke_role(
    user_id: uuid.UUID,
    role_id: uuid.UUID,
    session: DbSession,
    quotas: QuotaServiceDep,
    request_ctx: RequestCtx,
    actor: Annotated[Any, Depends(require(Permission.ROLE_MANAGE))],
) -> MessageResponse:
    target = await session.get(User, user_id)
    if target is None:
        raise NotFoundError("User", user_id)

    await quotas.revoke_role(target, role_id)
    await AuditService(session).record(
        "role.revoked",
        actor=actor,
        resource_type="user",
        resource_id=target.id,
        resource_label=target.username,
        message="Custom role revoked",
        request=request_ctx,
    )
    return MessageResponse(message="Role revoked")


@router.get(
    "/users/{user_id}/effective-permissions",
    response_model=list[str],
    summary="Resolved permissions for a user",
    description="The union of the built-in role and every active custom-role grant.",
)
async def effective_permissions(
    user_id: uuid.UUID,
    session: DbSession,
    quotas: QuotaServiceDep,
    _: Annotated[Any, Depends(require(Permission.USER_READ))],
) -> list[str]:
    target = await session.get(User, user_id)
    if target is None:
        raise NotFoundError("User", user_id)
    return sorted(p.value for p in await quotas.effective_permissions(target))


# --------------------------------------------------------------- integrity


@router.get(
    "/audit/verify",
    response_model=AuditChainVerification,
    summary="Verify the audit hash chain",
    description=(
        "Recomputes every audit entry's hash from its content and its predecessor's hash. "
        "A mismatch means an entry was modified or removed after it was written.\n\n"
        "This detects tampering; it does not prevent it. An attacker with write access to "
        "the database can rewrite the whole chain — export entries off-host if you need "
        "that guarantee."
    ),
)
async def verify_audit_chain(
    audit: AuditServiceDep,
    _: Annotated[Any, Depends(require(Permission.AUDIT_READ))],
    limit: int = 10_000,
) -> AuditChainVerification:
    return AuditChainVerification.model_validate(await audit.verify_chain(limit=limit))


@router.get(
    "/security/session-policy",
    response_model=SessionPolicyResponse,
    summary="Effective session and authentication policy",
)
async def session_policy(
    settings: SettingsDep,
    _: Annotated[Any, Depends(require(Permission.SYSTEM_READ))],
) -> SessionPolicyResponse:
    return SessionPolicyResponse(
        idle_timeout_seconds=settings.session_idle_timeout_seconds,
        absolute_timeout_seconds=settings.session_absolute_timeout_seconds,
        max_concurrent_sessions=settings.max_concurrent_sessions,
        mfa_required_globally=settings.mfa_required_globally,
        mfa_enforce_for_admins=settings.mfa_enforce_for_admins,
        sso_enabled=settings.sso_enabled,
    )
