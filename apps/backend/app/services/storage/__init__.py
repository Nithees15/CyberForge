# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Object storage: backend selection and the database-backed storage service."""

from app.services.storage.backends import (
    BackendStatus,
    FilesystemStorageBackend,
    S3StorageBackend,
    StorageBackend,
    StoredObject,
    utc_key_prefix,
)
from app.services.storage.service import (
    StorageService,
    get_storage_backend,
    initialize_storage,
    set_storage_backend,
    shutdown_storage,
)

__all__ = [
    "BackendStatus",
    "FilesystemStorageBackend",
    "S3StorageBackend",
    "StorageBackend",
    "StorageService",
    "StoredObject",
    "get_storage_backend",
    "initialize_storage",
    "set_storage_backend",
    "shutdown_storage",
    "utc_key_prefix",
]
