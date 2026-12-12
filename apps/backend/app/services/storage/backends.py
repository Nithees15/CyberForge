# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Object-storage backends.

One :class:`StorageBackend` protocol, two implementations (ADR-0010):

* :class:`S3StorageBackend`   — MinIO or any S3-compatible endpoint.
* :class:`FilesystemStorageBackend` — a local directory, used when MinIO is
  unavailable or deliberately not deployed.

The ``minio`` client is imported lazily so an installation using the filesystem
backend never loads it.
"""

from __future__ import annotations

import asyncio
import hashlib
import shutil
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import IO, Any, Protocol, cast, runtime_checkable

from app.core.config import Settings, get_settings
from app.core.errors import NotFoundError, StorageUnavailableError
from app.core.logging import get_logger

logger = get_logger(__name__)

#: Streaming chunk size. 5 MiB is the S3 minimum multipart part size and a
#: reasonable read granularity for local files too.
CHUNK_SIZE = 5 * 1024 * 1024


@dataclass(slots=True)
class StoredObject:
    """Result of a successful write."""

    key: str
    size_bytes: int
    checksum_sha256: str
    content_type: str
    backend: str


@dataclass(slots=True)
class BackendStatus:
    backend: str
    available: bool
    endpoint: str | None = None
    bucket: str | None = None
    error: str | None = None


@runtime_checkable
class StorageBackend(Protocol):
    """Minimal object-store contract."""

    @property
    def name(self) -> str: ...

    async def initialize(self) -> None: ...

    async def status(self) -> BackendStatus: ...

    async def put(
        self, key: str, data: IO[bytes] | bytes, *, content_type: str = "application/octet-stream"
    ) -> StoredObject: ...

    async def get(self, key: str) -> bytes: ...

    # Deliberately **not** `async def`. Implementations are async *generators*,
    # and an async generator function is a plain function returning an
    # AsyncIterator — declaring it `async def` here would mean callers had to
    # await it first, which no implementation supports.
    def stream(self, key: str) -> AsyncIterator[bytes]: ...

    async def delete(self, key: str) -> bool: ...

    async def exists(self, key: str) -> bool: ...

    async def size(self, key: str) -> int: ...

    async def presigned_url(self, key: str, *, expires_in_seconds: int = 900) -> str | None: ...

    async def capacity(self) -> tuple[int | None, int | None]: ...


def _digest_and_size(chunks: Iterator[bytes]) -> tuple[str, int]:
    hasher = hashlib.sha256()
    total = 0
    for chunk in chunks:
        hasher.update(chunk)
        total += len(chunk)
    return hasher.hexdigest(), total


class FilesystemStorageBackend:
    """Stores objects as files under a root directory.

    Object keys are treated as relative paths. Every key is resolved and checked
    to remain inside the root, so a crafted key containing ``..`` cannot write
    outside the store.
    """

    def __init__(self, root: str | Path) -> None:
        self._root = Path(root).resolve()

    @property
    def name(self) -> str:
        return "filesystem"

    @property
    def root(self) -> Path:
        return self._root

    def _resolve(self, key: str) -> Path:
        candidate = (self._root / key.lstrip("/")).resolve()
        if candidate != self._root and self._root not in candidate.parents:
            raise ValueError(f"Object key '{key}' escapes the storage root")
        return candidate

    async def initialize(self) -> None:
        await asyncio.to_thread(self._root.mkdir, parents=True, exist_ok=True)
        logger.info("filesystem_storage_ready", root=str(self._root))

    async def status(self) -> BackendStatus:
        try:
            exists = await asyncio.to_thread(self._root.is_dir)
            return BackendStatus(
                backend=self.name,
                available=exists,
                endpoint=str(self._root),
                error=None if exists else "Storage root does not exist",
            )
        except Exception as exc:  # noqa: BLE001
            return BackendStatus(backend=self.name, available=False, error=str(exc))

    async def put(
        self, key: str, data: IO[bytes] | bytes, *, content_type: str = "application/octet-stream"
    ) -> StoredObject:
        path = self._resolve(key)

        def _write() -> tuple[str, int]:
            path.parent.mkdir(parents=True, exist_ok=True)
            hasher = hashlib.sha256()
            total = 0
            # Write to a temporary sibling then rename, so a failed write never
            # leaves a half-written object visible under the real key.
            tmp = path.with_suffix(path.suffix + ".part")
            with tmp.open("wb") as handle:
                if isinstance(data, bytes):
                    handle.write(data)
                    hasher.update(data)
                    total = len(data)
                else:
                    while chunk := data.read(CHUNK_SIZE):
                        handle.write(chunk)
                        hasher.update(chunk)
                        total += len(chunk)
            tmp.replace(path)
            return hasher.hexdigest(), total

        checksum, size = await asyncio.to_thread(_write)
        return StoredObject(
            key=key,
            size_bytes=size,
            checksum_sha256=checksum,
            content_type=content_type,
            backend=self.name,
        )

    async def get(self, key: str) -> bytes:
        path = self._resolve(key)
        if not await asyncio.to_thread(path.is_file):
            raise NotFoundError("Object", key)
        return await asyncio.to_thread(path.read_bytes)

    async def stream(self, key: str) -> AsyncIterator[bytes]:
        path = self._resolve(key)
        if not await asyncio.to_thread(path.is_file):
            raise NotFoundError("Object", key)

        handle = await asyncio.to_thread(path.open, "rb")
        try:
            while chunk := await asyncio.to_thread(handle.read, CHUNK_SIZE):
                yield chunk
        finally:
            await asyncio.to_thread(handle.close)

    async def delete(self, key: str) -> bool:
        path = self._resolve(key)

        def _remove() -> bool:
            if path.is_file():
                path.unlink()
                return True
            return False

        return await asyncio.to_thread(_remove)

    async def exists(self, key: str) -> bool:
        return await asyncio.to_thread(self._resolve(key).is_file)

    async def size(self, key: str) -> int:
        path = self._resolve(key)
        if not await asyncio.to_thread(path.is_file):
            raise NotFoundError("Object", key)
        stat = await asyncio.to_thread(path.stat)
        return stat.st_size

    async def presigned_url(self, key: str, *, expires_in_seconds: int = 900) -> str | None:
        # A local directory has no signed-URL concept; downloads go through the
        # API, which is also where authorisation is enforced.
        return None

    async def capacity(self) -> tuple[int | None, int | None]:
        try:
            usage = await asyncio.to_thread(shutil.disk_usage, self._root)
            return usage.total, usage.free
        except Exception:  # noqa: BLE001
            return None, None


class S3StorageBackend:
    """MinIO / S3-compatible backend."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self._client: Any = None
        self._bucket = self._settings.s3_bucket
        self._error: str | None = None

    @property
    def name(self) -> str:
        return "s3"

    @property
    def bucket(self) -> str:
        return self._bucket

    def _build_client(self) -> Any:
        from minio import Minio  # noqa: PLC0415 — lazy import

        return Minio(
            self._settings.s3_endpoint,
            access_key=self._settings.s3_access_key,
            secret_key=self._settings.s3_secret_key,
            secure=self._settings.s3_secure,
        )

    async def _client_or_raise(self) -> Any:
        if self._client is None:
            raise StorageUnavailableError(
                self._error or "Object storage is not available. Check the MinIO service."
            )
        return self._client

    async def initialize(self) -> None:
        """Connect and ensure the bucket exists.

        Failure is recorded, not raised: the storage service falls back to the
        filesystem backend so the platform still boots.
        """
        try:
            client = await asyncio.to_thread(self._build_client)
            exists = await asyncio.to_thread(client.bucket_exists, self._bucket)
            if not exists:
                await asyncio.to_thread(client.make_bucket, self._bucket)
                logger.info("s3_bucket_created", bucket=self._bucket)
        except Exception as exc:
            self._error = str(exc)
            self._client = None
            raise StorageUnavailableError(f"Could not reach object storage: {exc}") from exc

        self._client = client
        self._error = None
        logger.info("s3_storage_ready", endpoint=self._settings.s3_endpoint, bucket=self._bucket)

    async def status(self) -> BackendStatus:
        if self._client is None:
            return BackendStatus(
                backend=self.name,
                available=False,
                endpoint=self._settings.s3_endpoint,
                bucket=self._bucket,
                error=self._error or "Not initialised",
            )
        try:
            available = await asyncio.to_thread(self._client.bucket_exists, self._bucket)
            return BackendStatus(
                backend=self.name,
                available=bool(available),
                endpoint=self._settings.s3_endpoint,
                bucket=self._bucket,
            )
        except Exception as exc:  # noqa: BLE001
            return BackendStatus(
                backend=self.name,
                available=False,
                endpoint=self._settings.s3_endpoint,
                bucket=self._bucket,
                error=str(exc),
            )

    async def put(
        self, key: str, data: IO[bytes] | bytes, *, content_type: str = "application/octet-stream"
    ) -> StoredObject:
        import io  # noqa: PLC0415

        client = await self._client_or_raise()

        def _upload() -> tuple[str, int]:
            if isinstance(data, bytes):
                payload = data
            else:
                payload = data.read()
            checksum = hashlib.sha256(payload).hexdigest()
            client.put_object(
                self._bucket,
                key,
                io.BytesIO(payload),
                length=len(payload),
                content_type=content_type,
            )
            return checksum, len(payload)

        checksum, size = await asyncio.to_thread(_upload)
        return StoredObject(
            key=key,
            size_bytes=size,
            checksum_sha256=checksum,
            content_type=content_type,
            backend=self.name,
        )

    async def get(self, key: str) -> bytes:
        client = await self._client_or_raise()

        def _download() -> bytes:
            response = None
            try:
                response = client.get_object(self._bucket, key)
                # The minio client is untyped; the response body is bytes.
                return cast("bytes", response.read())
            finally:
                if response is not None:
                    response.close()
                    response.release_conn()

        try:
            return await asyncio.to_thread(_download)
        except Exception as exc:
            if "NoSuchKey" in str(exc) or "not exist" in str(exc).lower():
                raise NotFoundError("Object", key) from exc
            raise StorageUnavailableError(f"Could not read '{key}': {exc}") from exc

    async def stream(self, key: str) -> AsyncIterator[bytes]:
        client = await self._client_or_raise()
        response = await asyncio.to_thread(client.get_object, self._bucket, key)
        try:
            while chunk := await asyncio.to_thread(response.read, CHUNK_SIZE):
                yield chunk
        finally:
            await asyncio.to_thread(response.close)
            await asyncio.to_thread(response.release_conn)

    async def delete(self, key: str) -> bool:
        client = await self._client_or_raise()
        try:
            await asyncio.to_thread(client.remove_object, self._bucket, key)
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("s3_delete_failed", key=key, error=str(exc))
            return False

    async def exists(self, key: str) -> bool:
        client = await self._client_or_raise()
        try:
            await asyncio.to_thread(client.stat_object, self._bucket, key)
            return True
        except Exception:  # noqa: BLE001
            return False

    async def size(self, key: str) -> int:
        client = await self._client_or_raise()
        try:
            stat = await asyncio.to_thread(client.stat_object, self._bucket, key)
        except Exception as exc:
            raise NotFoundError("Object", key) from exc
        return int(stat.size)

    async def presigned_url(self, key: str, *, expires_in_seconds: int = 900) -> str | None:
        client = await self._client_or_raise()
        try:
            return str(
                await asyncio.to_thread(
                    client.presigned_get_object,
                    self._bucket,
                    key,
                    expires=timedelta(seconds=expires_in_seconds),
                )
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("s3_presign_failed", key=key, error=str(exc))
            return None

    async def capacity(self) -> tuple[int | None, int | None]:
        # S3 has no notion of total capacity.
        return None, None


def utc_key_prefix(kind: str) -> str:
    """Date-partitioned key prefix, e.g. ``snapshot/2026/07/31/``.

    Partitioning keeps object listings manageable and makes retention sweeps a
    prefix scan rather than a full-bucket walk.
    """
    now = datetime.now(UTC)
    return f"{kind}/{now:%Y/%m/%d}/"
