# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Storage service: pairs the byte store with its PostgreSQL index.

Every write goes to the backend *and* records a :class:`StorageObject` row, so
listing, quota accounting and ownership checks are database operations rather
than bucket scans.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import PurePosixPath
from typing import IO, Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.errors import NotFoundError, PayloadTooLargeError, StorageUnavailableError
from app.core.logging import get_logger
from app.core.pagination import Page, PageParams
from app.db.base import utcnow
from app.models.enums import AuditAction, StorageKind
from app.models.storage import StorageObject
from app.models.user import User
from app.repositories.infrastructure import StorageObjectRepository
from app.services.audit_service import AuditService, RequestContext
from app.services.storage.backends import (
    BackendStatus,
    FilesystemStorageBackend,
    S3StorageBackend,
    StorageBackend,
    utc_key_prefix,
)

logger = get_logger(__name__)

_backend: StorageBackend | None = None


async def initialize_storage(settings: Settings | None = None) -> StorageBackend:
    """Select a storage backend at startup.

    When ``storage_backend='s3'`` but MinIO is unreachable, the service falls
    back to the filesystem backend and logs a warning rather than refusing to
    boot (ADR-0010) — a local-first platform should not be unusable because an
    optional service is down.
    """
    global _backend  # noqa: PLW0603 — application-scoped singleton
    settings = settings or get_settings()

    if settings.storage_backend == "filesystem":
        backend: StorageBackend = FilesystemStorageBackend(settings.storage_local_path)
        await backend.initialize()
        _backend = backend
        return backend

    s3 = S3StorageBackend(settings)
    try:
        await s3.initialize()
    except StorageUnavailableError as exc:
        logger.warning(
            "s3_unavailable_falling_back_to_filesystem",
            error=str(exc),
            path=settings.storage_local_path,
        )
        fallback = FilesystemStorageBackend(settings.storage_local_path)
        await fallback.initialize()
        _backend = fallback
        return fallback

    _backend = s3
    return s3


def get_storage_backend() -> StorageBackend:
    """Return the active backend, defaulting to a filesystem store."""
    global _backend  # noqa: PLW0603
    if _backend is None:
        _backend = FilesystemStorageBackend(get_settings().storage_local_path)
    return _backend


def set_storage_backend(backend: StorageBackend | None) -> None:
    """Override the backend — used by tests."""
    global _backend  # noqa: PLW0603
    _backend = backend


async def shutdown_storage() -> None:
    global _backend  # noqa: PLW0603
    _backend = None


def _safe_filename(filename: str) -> str:
    """Strip any directory component from a client-supplied filename.

    An uploaded name like ``../../etc/passwd`` must never influence the object
    key; only the final path segment is retained.
    """
    name = PurePosixPath(filename.replace("\\", "/")).name
    cleaned = "".join(ch for ch in name if ch.isalnum() or ch in "._- ()[]").strip()
    return (cleaned or "unnamed")[:255]


class StorageService:
    """Database-aware object storage."""

    def __init__(
        self,
        session: AsyncSession,
        backend: StorageBackend | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.backend = backend or get_storage_backend()
        self.repo = StorageObjectRepository(session)
        self.audit = AuditService(session)

    # ------------------------------------------------------------------ read
    async def get(self, object_id: uuid.UUID) -> StorageObject:
        obj = await self.repo.get(object_id)
        if obj is None:
            raise NotFoundError("Storage object", object_id)
        return obj

    async def list_objects(
        self,
        params: PageParams,
        *,
        kind: str | None = None,
        lab_id: uuid.UUID | None = None,
        owner_id: uuid.UUID | None = None,
    ) -> Page[StorageObject]:
        return await self.repo.paginate(params, kind=kind, lab_id=lab_id, owner_id=owner_id)

    async def usage(self) -> dict[str, Any]:
        by_kind = await self.repo.usage_by_kind()
        total_bytes = await self.repo.total_bytes()
        total_objects = await self.repo.count()
        status = await self.backend.status()
        capacity, free = await self.backend.capacity()
        return {
            "total_bytes": total_bytes,
            "total_objects": total_objects,
            "by_kind": by_kind,
            "backend": self.backend.name,
            "backend_available": status.available,
            "capacity_bytes": capacity,
            "free_bytes": free,
        }

    async def status(self) -> BackendStatus:
        return await self.backend.status()

    # ----------------------------------------------------------------- write
    async def store_bytes(
        self,
        payload: bytes | IO[bytes],
        *,
        filename: str,
        kind: StorageKind = StorageKind.UPLOAD,
        content_type: str = "application/octet-stream",
        owner: User | None = None,
        lab_id: uuid.UUID | None = None,
        expires_in_days: int | None = None,
        attributes: dict[str, Any] | None = None,
        request: RequestContext | None = None,
        audit: bool = True,
    ) -> StorageObject:
        """Write bytes to the backend and index them."""
        clean_name = _safe_filename(filename)
        if isinstance(payload, bytes) and len(payload) > self.settings.upload_max_bytes:
            raise PayloadTooLargeError(
                f"Upload of {len(payload)} bytes exceeds the "
                f"{self.settings.upload_max_bytes} byte limit"
            )

        key = f"{utc_key_prefix(kind.value)}{uuid.uuid4().hex}-{clean_name}"
        stored = await self.backend.put(key, payload, content_type=content_type)

        obj = StorageObject(
            bucket=getattr(self.backend, "bucket", "local"),
            object_key=stored.key,
            filename=clean_name,
            kind=kind.value,
            content_type=content_type,
            size_bytes=stored.size_bytes,
            checksum_sha256=stored.checksum_sha256,
            backend=stored.backend,
            owner_id=owner.id if owner else None,
            lab_id=lab_id,
            expires_at=utcnow() + timedelta(days=expires_in_days) if expires_in_days else None,
            attributes=attributes or {},
        )
        self.session.add(obj)
        await self.session.flush()

        if audit:
            await self.audit.record(
                AuditAction.STORAGE_UPLOADED,
                actor=owner,
                resource_type="storage_object",
                resource_id=obj.id,
                resource_label=clean_name,
                message=f"Stored {stored.size_bytes} bytes as '{kind.value}'",
                context={"key": stored.key, "backend": stored.backend},
                request=request,
            )
        return obj

    async def read(self, obj: StorageObject) -> bytes:
        data = await self.backend.get(obj.object_key)
        obj.download_count += 1
        obj.last_accessed_at = utcnow()
        await self.session.flush()
        return data

    async def stream(self, obj: StorageObject) -> AsyncIterator[bytes]:
        obj.download_count += 1
        obj.last_accessed_at = utcnow()
        await self.session.flush()
        return self.backend.stream(obj.object_key)

    async def presigned_url(
        self, obj: StorageObject, *, expires_in_seconds: int = 900
    ) -> str | None:
        return await self.backend.presigned_url(
            obj.object_key, expires_in_seconds=expires_in_seconds
        )

    async def delete(
        self,
        obj: StorageObject,
        *,
        actor: User | None = None,
        hard: bool = False,
        request: RequestContext | None = None,
    ) -> None:
        """Remove an object.

        A soft delete leaves the bytes in place so the row can be restored; a
        hard delete removes the bytes first, then the row — that ordering means
        a failure leaves an orphaned row (visible, fixable) rather than an
        orphaned object (invisible, billable).
        """
        if hard:
            await self.backend.delete(obj.object_key)
        await self.repo.delete(obj, hard=hard)

        await self.audit.record(
            AuditAction.STORAGE_DELETED,
            actor=actor,
            resource_type="storage_object",
            resource_id=obj.id,
            resource_label=obj.filename,
            message=f"{'Permanently deleted' if hard else 'Soft-deleted'} stored object",
            request=request,
        )

    async def purge_expired(self) -> int:
        """Delete objects past their retention date. Invoked by the CLI."""
        expired = await self.repo.list_expired()
        for obj in expired:
            await self.backend.delete(obj.object_key)
            await self.repo.delete(obj, hard=True)
        if expired:
            logger.info("storage_expired_objects_purged", count=len(expired))
        return len(expired)
