# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Object-storage schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import Field, field_validator

from app.models.enums import StorageKind
from app.schemas.common import SchemaBase, StrictSchemaBase


class StorageObjectResponse(SchemaBase):
    id: str
    bucket: str
    object_key: str
    filename: str
    kind: str
    content_type: str
    size_bytes: int
    size_human: str
    checksum_sha256: str | None = None
    backend: str
    owner_id: str | None = None
    lab_id: str | None = None
    expires_at: datetime | None = None
    download_count: int = 0
    created_at: datetime


class StorageUploadResponse(StorageObjectResponse):
    download_url: str | None = Field(
        default=None, description="Relative API path to download this object."
    )


class StorageUsageEntry(SchemaBase):
    kind: str
    count: int
    bytes: int
    bytes_human: str


class StorageUsageResponse(SchemaBase):
    total_bytes: int
    total_bytes_human: str
    total_objects: int
    by_kind: list[StorageUsageEntry] = Field(default_factory=list)
    backend: str
    backend_available: bool
    #: Free space on the volume backing the store, when it is knowable.
    capacity_bytes: int | None = None
    free_bytes: int | None = None


class PresignedUrlRequest(StrictSchemaBase):
    expires_in_seconds: int = Field(default=900, ge=60, le=86_400)


class PresignedUrlResponse(SchemaBase):
    url: str
    expires_at: datetime
    method: str = "GET"


class StorageBackendStatus(SchemaBase):
    backend: str = Field(description="'s3' | 'filesystem'")
    available: bool
    endpoint: str | None = None
    bucket: str | None = None
    error: str | None = None
    checked_at: datetime


class UploadMetadata(StrictSchemaBase):
    """Multipart form fields accompanying a file upload."""

    kind: StorageKind = StorageKind.UPLOAD
    lab_id: str | None = None
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)
    attributes: dict[str, Any] = Field(default_factory=dict)

    @field_validator("kind")
    @classmethod
    def _restrict_user_uploads(cls, value: StorageKind) -> StorageKind:
        """Users may not forge system-owned classifications.

        Snapshots, reports and plugin packages are created by the platform, not
        by an upload — allowing a client to mint one would corrupt storage
        accounting and the snapshot inventory.
        """
        reserved = {
            StorageKind.SNAPSHOT,
            StorageKind.REPORT,
            StorageKind.PLUGIN_PACKAGE,
            StorageKind.BACKUP,
        }
        if value in reserved:
            raise ValueError(
                f"'{value.value}' objects are created by the platform and cannot be uploaded directly"
            )
        return value
