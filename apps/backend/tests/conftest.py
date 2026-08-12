# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Shared pytest fixtures.

The suite runs entirely against in-memory SQLite with no external services
(ADR-0003), so `pytest` works offline on a clean checkout. Docker, Redis and
MinIO are replaced by fakes/fallbacks that satisfy the same protocols the
production implementations do — which means the tests exercise the real code
paths rather than a parallel test-only implementation.
"""

from __future__ import annotations

import io
import os
import tarfile
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any

# Configure the environment *before* importing anything that reads settings.
os.environ.setdefault("CYBERFORGE_ENV", "test")
os.environ.setdefault("CYBERFORGE_DATABASE_URL", "sqlite+aiosqlite:///:memory:")
os.environ.setdefault("CYBERFORGE_SECRET_KEY", "test-secret-key-that-is-long-enough-0123456789")
os.environ.setdefault("CYBERFORGE_LOG_LEVEL", "ERROR")
os.environ.setdefault("CYBERFORGE_DOCKER_ENABLED", "false")
os.environ.setdefault("CYBERFORGE_REDIS_OPTIONAL", "true")
os.environ.setdefault("CYBERFORGE_STORAGE_BACKEND", "filesystem")
os.environ.setdefault("CYBERFORGE_RATE_LIMIT_ENABLED", "false")
os.environ.setdefault("CYBERFORGE_CSRF_ENABLED", "false")
os.environ.setdefault("CYBERFORGE_BOOTSTRAP_ENABLED", "false")
os.environ.setdefault("CYBERFORGE_PLUGINS_AUTOLOAD", "false")

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from app.core.config import get_settings
from app.core.errors import DockerOperationError
from app.core.permissions import Role
from app.core.security import hash_password
from app.db.base import Base
from app.db.session import configure_session_factory, get_db
from app.models import Lab, LabService, User
from app.models.enums import LabStatus
from app.services.docker import set_docker_adapter
from app.services.docker.adapter import (
    ContainerInfo,
    ContainerSpec,
    EngineInfo,
    NetworkInfo,
    NetworkSpec,
)
from app.services.storage.service import set_storage_backend


def _tar_bytes(members: dict[str, bytes]) -> bytes:
    """Build a real uncompressed tar, the same shape `docker cp` produces."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for name, content in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(content)
            archive.addfile(info, io.BytesIO(content))
    return buffer.getvalue()


# --------------------------------------------------------------- fake docker


class FakeDockerAdapter:
    """In-memory Docker adapter.

    Satisfies the same ``DockerAdapter`` protocol as the real engine, so the
    lifecycle service under test is the production one — only the engine is
    substituted.
    """

    def __init__(self, *, available: bool = True) -> None:
        self._available = available
        self.containers: dict[str, ContainerInfo] = {}
        self.networks: dict[str, NetworkInfo] = {}
        self.images: set[str] = {"nginx:1.27-alpine", "alpine:3.20"}
        self.calls: list[tuple[str, Any]] = []
        #: `(container_id, path) -> tar bytes` a test wants `get_archive` to
        #: return. Anything not seeded gets a small generated archive.
        self.archives: dict[tuple[str, str], bytes] = {}
        #: What `put_archive` was handed, keyed the same way.
        self.restored: dict[tuple[str, str], bytes] = {}
        #: `reference -> [BuildEvent, ...]` a test wants `build_image` to
        #: replay. Unseeded references get a plausible successful build.
        self.build_events: dict[str, list[Any]] = {}
        self._counter = 0

    @property
    def available(self) -> bool:
        return self._available

    async def ping(self) -> bool:
        return self._available

    async def info(self) -> EngineInfo:
        if not self._available:
            return EngineInfo(available=False, error="fake adapter is offline")
        running = sum(1 for c in self.containers.values() if c.state == "running")
        return EngineInfo(
            available=True,
            version="fake-1.0",
            containers_total=len(self.containers),
            containers_running=running,
            images_total=len(self.images),
        )

    async def close(self) -> None:
        return None

    def _next_id(self, prefix: str) -> str:
        self._counter += 1
        return f"{prefix}{self._counter:012d}"

    # -- containers ---------------------------------------------------------
    async def list_containers(
        self, *, all_containers: bool = True, labels: dict[str, str] | None = None
    ) -> list[ContainerInfo]:
        results = list(self.containers.values())
        if labels:
            results = [c for c in results if all(c.labels.get(k) == v for k, v in labels.items())]
        if not all_containers:
            results = [c for c in results if c.state == "running"]
        return results

    async def get_container(self, container_id: str) -> ContainerInfo | None:
        by_id = self.containers.get(container_id)
        if by_id:
            return by_id
        return next((c for c in self.containers.values() if c.name == container_id), None)

    async def create_container(self, spec: ContainerSpec) -> ContainerInfo:
        self.calls.append(("create_container", spec.name))
        container_id = self._next_id("c")
        info = ContainerInfo(
            id=container_id,
            name=spec.name,
            image=spec.image,
            state="created",
            status="Created",
            labels=dict(spec.labels),
            networks=list(spec.networks),
        )
        self.containers[container_id] = info
        return info

    async def start_container(self, container_id: str) -> None:
        self.calls.append(("start_container", container_id))
        if (info := self.containers.get(container_id)) is not None:
            info.state = "running"
            info.status = "Up"

    async def stop_container(self, container_id: str, *, timeout: int = 10) -> None:
        self.calls.append(("stop_container", container_id))
        if (info := self.containers.get(container_id)) is not None:
            info.state = "exited"

    async def restart_container(self, container_id: str, *, timeout: int = 10) -> None:
        await self.start_container(container_id)

    async def pause_container(self, container_id: str) -> None:
        self.calls.append(("pause_container", container_id))
        if (info := self.containers.get(container_id)) is not None:
            info.state = "paused"

    async def unpause_container(self, container_id: str) -> None:
        self.calls.append(("unpause_container", container_id))
        if (info := self.containers.get(container_id)) is not None:
            info.state = "running"

    async def remove_container(
        self, container_id: str, *, force: bool = False, volumes: bool = False
    ) -> None:
        self.calls.append(("remove_container", container_id))
        self.containers.pop(container_id, None)

    async def container_logs(
        self,
        container_id: str,
        *,
        tail: int = 200,
        since: datetime | None = None,
        timestamps: bool = False,
    ) -> list[str]:
        return [f"log line {i}" for i in range(min(tail, 3))]

    async def container_stats(self, container_id: str) -> Any:
        return None

    async def exec_command(self, container_id: str, command: list[str], **kwargs: Any) -> Any:
        from app.services.docker.adapter import ExecResult

        self.calls.append(("exec_command", (container_id, command)))
        return ExecResult(exit_code=0, stdout=" ".join(command), stderr="", duration_ms=1)

    # -- build --------------------------------------------------------------
    async def build_image(self, spec: Any) -> Any:
        """Replay whatever `build_events` a test seeded, keyed by reference.

        Default is a plausible successful build, so a test that only cares that
        a build *ran* does not have to script one.
        """
        self.calls.append(("build_image", spec.reference))
        events = self.build_events.get(spec.reference)
        if events is None:
            from app.services.docker.adapter import BuildEvent

            events = [
                BuildEvent(stream="Step 1/2 : FROM alpine:3.20\n"),
                BuildEvent(stream="Step 2/2 : RUN echo hi\n"),
                BuildEvent(image_id=f"sha256:{self._next_id('b')}"),
            ]
        for event in events:
            yield event

    # -- archives -----------------------------------------------------------
    async def get_archive(self, container_id: str, path: str, *, max_bytes: int) -> bytes:
        self.calls.append(("get_archive", (container_id, path)))
        payload = self.archives.get((container_id, path))
        if payload is None:
            # A real tar, so a caller that unpacks or hashes it behaves the same
            # way it would against the engine.
            payload = _tar_bytes({f"{path.rsplit('/', 1)[-1]}/data.txt": b"lab data\n"})
        if len(payload) > max_bytes:
            raise DockerOperationError(f"'{path}' exceeds the {max_bytes} byte capture limit")
        return payload

    async def put_archive(self, container_id: str, path: str, data: bytes) -> None:
        self.calls.append(("put_archive", (container_id, path, len(data))))
        self.restored[(container_id, path)] = data

    # -- networks -----------------------------------------------------------
    async def list_networks(self, *, labels: dict[str, str] | None = None) -> list[NetworkInfo]:
        return list(self.networks.values())

    async def get_network(self, network_id: str) -> NetworkInfo | None:
        by_id = self.networks.get(network_id)
        if by_id:
            return by_id
        return next((n for n in self.networks.values() if n.name == network_id), None)

    async def create_network(self, spec: NetworkSpec) -> NetworkInfo:
        self.calls.append(("create_network", spec.name))
        network_id = self._next_id("n")
        info = NetworkInfo(
            id=network_id,
            name=spec.name,
            driver=spec.driver,
            internal=spec.internal,
            subnet=spec.subnet,
            labels=dict(spec.labels),
        )
        self.networks[network_id] = info
        return info

    async def remove_network(self, network_id: str) -> None:
        self.networks.pop(network_id, None)

    async def connect_container(
        self, network_id: str, container_id: str, *, aliases: list[str] | None = None
    ) -> None:
        return None

    async def disconnect_container(
        self, network_id: str, container_id: str, *, force: bool = False
    ) -> None:
        return None

    # -- images & volumes ---------------------------------------------------
    async def list_images(self) -> list[Any]:
        from app.services.docker.adapter import ImageInfo

        return [ImageInfo(id=f"sha256:{name}", tags=[name]) for name in self.images]

    async def pull_image(self, reference: str) -> Any:
        from app.services.docker.adapter import ImageInfo

        self.calls.append(("pull_image", reference))
        self.images.add(reference)
        return ImageInfo(id=f"sha256:{reference}", tags=[reference])

    async def remove_image(self, image_id: str, *, force: bool = False) -> None:
        self.images.discard(image_id)

    async def image_exists(self, reference: str) -> bool:
        return reference in self.images

    async def list_volumes(self, *, labels: dict[str, str] | None = None) -> list[Any]:
        return []

    async def create_volume(self, name: str, *, labels: dict[str, str] | None = None) -> Any:
        from app.services.docker.adapter import VolumeInfo

        return VolumeInfo(name=name)

    async def remove_volume(self, name: str, *, force: bool = False) -> None:
        return None

    async def prune(self, resource: str) -> tuple[list[str], int]:
        return [], 0


# ------------------------------------------------------------- db fixtures


@pytest_asyncio.fixture
async def engine() -> AsyncIterator[Any]:
    """Fresh in-memory SQLite database per test.

    StaticPool keeps every connection pointed at the same in-memory database —
    without it each connection would get its own empty one.
    """
    test_engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
        json_serializer=lambda value: __import__("json").dumps(value, default=str),
    )
    async with test_engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    yield test_engine
    await test_engine.dispose()


@pytest_asyncio.fixture
async def session_factory(engine: Any) -> async_sessionmaker[AsyncSession]:
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    configure_session_factory(factory)
    return factory


@pytest_asyncio.fixture
async def session(session_factory: async_sessionmaker[AsyncSession]) -> AsyncIterator[AsyncSession]:
    async with session_factory() as db_session:
        yield db_session
        await db_session.rollback()


# ---------------------------------------------------------- domain fixtures


@pytest_asyncio.fixture
async def admin_user(session: AsyncSession) -> User:
    user = User(
        email="admin@test.local",
        username="admin",
        full_name="Test Administrator",
        hashed_password=hash_password("TestPassw0rd!23"),
        role=Role.ADMINISTRATOR.value,
        is_active=True,
        is_superuser=True,
        is_verified=True,
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)
    return user


@pytest_asyncio.fixture
async def student_user(session: AsyncSession) -> User:
    user = User(
        email="student@test.local",
        username="student",
        hashed_password=hash_password("TestPassw0rd!23"),
        role=Role.STUDENT.value,
        is_active=True,
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)
    return user


@pytest_asyncio.fixture
async def sample_lab(session: AsyncSession, admin_user: User) -> Lab:
    lab = Lab(
        slug="sample-lab",
        name="Sample Lab",
        description="A lab used by the test suite.",
        status=LabStatus.DRAFT.value,
        category="web",
        difficulty="beginner",
        owner_id=admin_user.id,
        memory_limit_mb=512,
    )
    session.add(lab)
    await session.flush()

    session.add(
        LabService(
            lab_id=lab.id,
            name="web",
            image="nginx:1.27-alpine",
            networks=["labnet"],
            memory_limit_mb=128,
            position=0,
        )
    )
    await session.commit()
    await session.refresh(lab)
    return lab


# -------------------------------------------------------------- infra fakes


@pytest.fixture
def fake_docker() -> AsyncIterator[FakeDockerAdapter]:
    adapter = FakeDockerAdapter(available=True)
    set_docker_adapter(adapter)  # type: ignore[arg-type]
    yield adapter
    set_docker_adapter(None)


@pytest.fixture
def offline_docker() -> AsyncIterator[Any]:
    """A null adapter, for asserting graceful degradation."""
    from app.services.docker.null import NullDockerAdapter

    adapter = NullDockerAdapter("docker is offline in this test")
    set_docker_adapter(adapter)  # type: ignore[arg-type]
    yield adapter
    set_docker_adapter(None)


@pytest_asyncio.fixture
async def temp_storage(tmp_path: Any) -> AsyncIterator[Any]:
    from app.services.storage.backends import FilesystemStorageBackend

    backend = FilesystemStorageBackend(tmp_path / "storage")
    # `initialize()` creates the root directory. Without it `status()` correctly
    # reports the backend as unavailable, which is the production behaviour.
    await backend.initialize()
    set_storage_backend(backend)
    yield backend
    set_storage_backend(None)


@pytest.fixture(autouse=True)
def deterministic_host_resources(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give the resource monitor a fixed, generous view of the host.

    Lab lifecycle refuses to start a lab when the machine is short on memory,
    which is correct behaviour and completely wrong to depend on in a test: the
    suite would pass or fail according to how much RAM the developer's machine
    happened to have free, and did — six lifecycle tests failed only when enough
    other tests ran first to make the host busy.

    Tests that want to exercise the *refusal* path override `availability`
    themselves.
    """
    from app.services.resource_monitor import ResourceMonitor

    async def plenty(
        self: ResourceMonitor,
        *,
        allocated_memory_mb: int = 0,
        allocated_cpu_cores: float = 0.0,
    ) -> dict[str, Any]:
        # Mirrors the real return shape exactly — a stub that drops a field
        # fails at the response model instead of where the mistake is.
        return {
            "cpu_cores_available": 8.0,
            "memory_available_mb": 16_384,
            "disk_available_mb": 102_400,
            "can_start_lab": True,
            "reason": None,
            "allocated_memory_mb": allocated_memory_mb,
            "allocated_cpu_cores": round(allocated_cpu_cores, 2),
        }

    monkeypatch.setattr(ResourceMonitor, "availability", plenty)


# ------------------------------------------------------------ HTTP fixtures


@pytest_asyncio.fixture
async def client(
    session_factory: async_sessionmaker[AsyncSession],
    fake_docker: FakeDockerAdapter,
    temp_storage: Any,
) -> AsyncIterator[AsyncClient]:
    """ASGI client with the database dependency overridden.

    Lifespan is *not* run: startup would try to reach Redis and MinIO. The
    fixtures above install the equivalent fakes directly, which keeps the tests
    fast and hermetic.
    """
    from app.main import create_app

    app = create_app()

    async def override_get_db(request: Request) -> AsyncIterator[AsyncSession]:
        # `request.state.db` is not incidental: `UnitOfWorkMiddleware` reads it
        # to commit before the response is sent. Omitting it here would leave
        # that middleware silently inert for the whole API suite.
        async with session_factory() as db_session:
            request.state.db = db_session
            try:
                yield db_session
                await db_session.commit()
            except Exception:
                await db_session.rollback()
                raise

    app.dependency_overrides[get_db] = override_get_db

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test", timeout=30.0
    ) as http_client:
        yield http_client

    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def auth_client(client: AsyncClient, admin_user: User) -> AsyncClient:
    """Client authenticated as the administrator."""
    response = await client.post(
        "/api/v1/auth/login",
        json={"identifier": "admin", "password": "TestPassw0rd!23"},
        headers={"X-Client-Type": "api"},
    )
    assert response.status_code == 200, response.text
    token = response.json()["access_token"]
    client.headers.update({"Authorization": f"Bearer {token}", "X-Client-Type": "api"})
    return client


@pytest.fixture
def settings() -> Any:
    return get_settings()
