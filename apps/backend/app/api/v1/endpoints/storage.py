# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Object-storage endpoints: uploads, downloads, usage."""

from __future__ import annotations

import json
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from fastapi.responses import StreamingResponse

from app.api.deps import (
    CurrentUser,
    Pagination,
    RequestCtx,
    SettingsDep,
    StorageServiceDep,
    require,
)
from app.core.errors import (
    BadRequestError,
    NotFoundError,
    PayloadTooLargeError,
    PermissionDeniedError,
)
from app.core.permissions import Permission
from app.models.enums import StorageKind
from app.models.storage import StorageObject
from app.models.user import User
from app.schemas.common import MessageResponse, PageResponse
from app.schemas.storage import (
    PresignedUrlRequest,
    PresignedUrlResponse,
    StorageBackendStatus,
    StorageObjectResponse,
    StorageUploadResponse,
    StorageUsageEntry,
    StorageUsageResponse,
)
from app.services.report_service import _bytes as human_bytes

router = APIRouter(prefix="/storage", tags=["Storage"])

#: Read uploads in chunks so a large file never lands in memory whole.
UPLOAD_CHUNK_SIZE = 1024 * 1024


def _object_dict(obj: Any) -> dict[str, Any]:
    return {
        **obj.to_dict(),
        "id": str(obj.id),
        "owner_id": str(obj.owner_id) if obj.owner_id else None,
        "lab_id": str(obj.lab_id) if obj.lab_id else None,
        "size_human": obj.size_human,
    }


def _can_access(obj: StorageObject, user: User) -> bool:
    """Owner, or anyone holding the elevated storage read grant."""
    if obj.owner_id is None:
        return True
    return obj.owner_id == user.id or user.has_permission(Permission.SYSTEM_MANAGE)


@router.get(
    "",
    response_model=PageResponse[StorageObjectResponse],
    summary="List stored objects",
)
async def list_objects(
    storage: StorageServiceDep,
    params: Pagination,
    user: Annotated[Any, Depends(require(Permission.STORAGE_READ))],
    kind: str | None = None,
    lab_id: uuid.UUID | None = None,
    mine_only: bool = False,
) -> PageResponse[StorageObjectResponse]:
    page = await storage.list_objects(
        params, kind=kind, lab_id=lab_id, owner_id=user.id if mine_only else None
    )
    return PageResponse.from_page(
        page, [StorageObjectResponse.model_validate(_object_dict(o)) for o in page.items]
    )


@router.get(
    "/usage",
    response_model=StorageUsageResponse,
    summary="Storage usage",
    description="Object counts and byte totals per classification, plus backend health.",
)
async def usage(
    storage: StorageServiceDep,
    _: Annotated[Any, Depends(require(Permission.STORAGE_READ))],
) -> StorageUsageResponse:
    data = await storage.usage()
    return StorageUsageResponse(
        total_bytes=data["total_bytes"],
        total_bytes_human=human_bytes(data["total_bytes"]),
        total_objects=data["total_objects"],
        by_kind=[
            StorageUsageEntry(
                kind=kind,
                count=entry["count"],
                bytes=entry["bytes"],
                bytes_human=human_bytes(entry["bytes"]),
            )
            for kind, entry in data["by_kind"].items()
        ],
        backend=data["backend"],
        backend_available=data["backend_available"],
        capacity_bytes=data["capacity_bytes"],
        free_bytes=data["free_bytes"],
    )


@router.get(
    "/status",
    response_model=StorageBackendStatus,
    summary="Storage backend status",
    description=(
        "Which backend is active and whether it is reachable. CyberForge falls back from MinIO "
        "to a local filesystem store when object storage is unavailable (ADR-0010), so a "
        "`filesystem` backend here may mean MinIO could not be reached at startup."
    ),
)
async def backend_status(storage: StorageServiceDep, user: CurrentUser) -> StorageBackendStatus:
    status_obj = await storage.status()
    from app.db.base import utcnow  # noqa: PLC0415

    return StorageBackendStatus(
        backend=status_obj.backend,
        available=status_obj.available,
        endpoint=status_obj.endpoint,
        bucket=status_obj.bucket,
        error=status_obj.error,
        checked_at=utcnow(),
    )


@router.post(
    "/upload",
    response_model=StorageUploadResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a file",
    description=(
        "Multipart upload. `kind` classifies the object; platform-owned classifications "
        "(`snapshot`, `report`, `backup`, `plugin_package`) are rejected — those are produced "
        "by the platform, and letting a client mint one would corrupt storage accounting.\n\n"
        "The uploaded filename is sanitised to its final path segment before it influences the "
        "object key."
    ),
)
async def upload(
    storage: StorageServiceDep,
    request_ctx: RequestCtx,
    settings: SettingsDep,
    user: Annotated[Any, Depends(require(Permission.STORAGE_WRITE))],
    file: Annotated[UploadFile, File(description="The file to upload.")],
    kind: Annotated[str, Form()] = StorageKind.UPLOAD.value,
    lab_id: Annotated[str | None, Form()] = None,
    expires_in_days: Annotated[int | None, Form()] = None,
    attributes: Annotated[str | None, Form(description="JSON object of extra metadata.")] = None,
) -> StorageUploadResponse:
    try:
        storage_kind = StorageKind(kind)
    except ValueError as exc:
        raise BadRequestError(f"'{kind}' is not a valid storage classification") from exc

    reserved = {
        StorageKind.SNAPSHOT,
        StorageKind.REPORT,
        StorageKind.PLUGIN_PACKAGE,
        StorageKind.BACKUP,
    }
    if storage_kind in reserved:
        raise PermissionDeniedError(
            f"'{storage_kind.value}' objects are created by the platform and cannot be uploaded directly"
        )

    parsed_attributes: dict[str, Any] = {}
    if attributes:
        try:
            parsed_attributes = json.loads(attributes)
            if not isinstance(parsed_attributes, dict):
                raise ValueError
        except (json.JSONDecodeError, ValueError) as exc:
            raise BadRequestError("'attributes' must be a JSON object") from exc

    # Stream into memory in bounded chunks so the size limit is enforced even
    # when Content-Length is absent (chunked transfer encoding).
    chunks: list[bytes] = []
    total = 0
    while chunk := await file.read(UPLOAD_CHUNK_SIZE):
        total += len(chunk)
        if total > settings.upload_max_bytes:
            raise PayloadTooLargeError(f"Upload exceeds the {settings.upload_max_bytes} byte limit")
        chunks.append(chunk)

    obj = await storage.store_bytes(
        b"".join(chunks),
        filename=file.filename or "upload.bin",
        kind=storage_kind,
        content_type=file.content_type or "application/octet-stream",
        owner=user,
        lab_id=uuid.UUID(lab_id) if lab_id else None,
        expires_in_days=expires_in_days,
        attributes=parsed_attributes,
        request=request_ctx,
    )
    return StorageUploadResponse.model_validate(
        {**_object_dict(obj), "download_url": f"/api/v1/storage/{obj.id}/download"}
    )


@router.get("/{object_id}", response_model=StorageObjectResponse, summary="Get object metadata")
async def get_object(
    object_id: uuid.UUID,
    storage: StorageServiceDep,
    user: Annotated[Any, Depends(require(Permission.STORAGE_READ))],
) -> StorageObjectResponse:
    obj = await storage.get(object_id)
    if not _can_access(obj, user):
        raise NotFoundError("Storage object", object_id)
    return StorageObjectResponse.model_validate(_object_dict(obj))


@router.get(
    "/{object_id}/download",
    summary="Download an object",
    response_class=StreamingResponse,
    description="Streams the object. Authorisation is enforced here rather than by a signed URL.",
)
async def download(
    object_id: uuid.UUID,
    storage: StorageServiceDep,
    user: Annotated[Any, Depends(require(Permission.STORAGE_READ))],
) -> StreamingResponse:
    obj = await storage.get(object_id)
    if not _can_access(obj, user):
        raise NotFoundError("Storage object", object_id)

    stream = await storage.stream(obj)
    return StreamingResponse(
        stream,
        media_type=obj.content_type,
        headers={
            "Content-Disposition": f'attachment; filename="{obj.filename}"',
            "Content-Length": str(obj.size_bytes),
            "X-Checksum-SHA256": obj.checksum_sha256 or "",
        },
    )


@router.post(
    "/{object_id}/presign",
    response_model=PresignedUrlResponse,
    summary="Create a presigned download URL",
    description=(
        "Only available on the S3/MinIO backend. Returns 501 on the filesystem backend, where "
        "there is no signed-URL concept — use the streaming download endpoint instead."
    ),
    responses={501: {"description": "The active storage backend does not support presigned URLs."}},
)
async def presign(
    object_id: uuid.UUID,
    payload: PresignedUrlRequest,
    storage: StorageServiceDep,
    user: Annotated[Any, Depends(require(Permission.STORAGE_READ))],
) -> PresignedUrlResponse:
    from datetime import timedelta  # noqa: PLC0415

    from app.core.errors import NotImplementedYetError  # noqa: PLC0415
    from app.db.base import utcnow  # noqa: PLC0415

    obj = await storage.get(object_id)
    if not _can_access(obj, user):
        raise NotFoundError("Storage object", object_id)

    url = await storage.presigned_url(obj, expires_in_seconds=payload.expires_in_seconds)
    if url is None:
        raise NotImplementedYetError(
            "Presigned URLs on the filesystem storage backend",
            planned_for="whenever MinIO is the active backend — use /download instead",
        )
    return PresignedUrlResponse(
        url=url, expires_at=utcnow() + timedelta(seconds=payload.expires_in_seconds)
    )


@router.delete("/{object_id}", response_model=MessageResponse, summary="Delete an object")
async def delete_object(
    object_id: uuid.UUID,
    storage: StorageServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.STORAGE_DELETE))],
    hard: bool = Query(False, description="Also remove the bytes from the backend."),
) -> MessageResponse:
    obj = await storage.get(object_id)
    if not _can_access(obj, user):
        raise NotFoundError("Storage object", object_id)
    await storage.delete(obj, actor=user, hard=hard, request=request_ctx)
    return MessageResponse(
        message="Object deleted",
        detail="Bytes removed from the backend" if hard else "Soft-deleted; bytes retained",
    )
