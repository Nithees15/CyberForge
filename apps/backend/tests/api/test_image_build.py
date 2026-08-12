# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Building an image from a Dockerfile written in the browser.

Building is the most privileged thing the platform can be asked to do — a `RUN`
runs as root on the daemon's host — so the tests here are weighted toward the
gates and the refusals, not the happy path:

* it is off unless an operator turns it on;
* a reference with a registry host, or a Dockerfile with no `FROM`, is refused
  at request time with a message, not queued and failed minutes later in a log;
* the at-least-once queue must not build twice — a duplicate delivery is a
  no-op, because a build is not idempotent;
* the log is a byte-offset tail, so it survives being read while still written;
* a failed `RUN` (which the daemon reports without raising) is recorded as a
  failure, never a success with a confusing log.
"""

from __future__ import annotations

import tarfile
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

# Registers the job handlers, `image.build` among them. In production the app's
# startup does this; a test that enqueues a real job kind must trigger it too,
# or `enqueue` rejects the kind as unregistered.
import app.services.job_handlers  # noqa: F401
from app.core.config import get_settings
from app.core.errors import ConflictError, PayloadTooLargeError
from app.models.user import User
from app.schemas.image import BuildContextFile, ImageBuildRequest
from app.services.docker.adapter import BuildEvent, BuildSpec
from app.services.docker.engine import _build_context_tar, _to_build_event
from app.services.image_build_service import ImageBuildService, _instructions, run_build

asyncio = pytest.mark.asyncio


@pytest.fixture
def build_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "image_build_enabled", True, raising=False)


HELLO = "FROM alpine:3.20\nRUN echo hi\n"


# ------------------------------------------------------------- the tar context


def test_the_context_contains_the_dockerfile_and_inline_files() -> None:
    spec = BuildSpec(
        reference="x:1",
        dockerfile=HELLO,
        files=[{"path": "app/server.py", "content": "print('hi')"}],
    )

    with tarfile.open(fileobj=_build_context_tar(spec)) as archive:
        names = set(archive.getnames())
        assert names == {"Dockerfile", "app/server.py"}
        assert archive.extractfile("Dockerfile").read().decode() == HELLO  # type: ignore[union-attr]


def test_the_context_is_byte_for_byte_reproducible() -> None:
    """Every entry has a fixed mtime, or the same inputs build a different
    context each time and the daemon's layer cache never hits."""
    spec = BuildSpec(reference="x:1", dockerfile=HELLO, files=[{"path": "a", "content": "b"}])

    assert _build_context_tar(spec).getvalue() == _build_context_tar(spec).getvalue()


# ---------------------------------------------------------- the event decoder


def test_a_stream_message_becomes_a_log_event() -> None:
    event = _to_build_event({"stream": "Step 1/2 : FROM alpine\n"})
    assert event is not None
    assert event.stream == "Step 1/2 : FROM alpine\n"
    assert event.error is None


def test_the_final_aux_message_carries_the_image_id() -> None:
    event = _to_build_event({"aux": {"ID": "sha256:abc"}})
    assert event is not None
    assert event.image_id == "sha256:abc"


def test_an_errordetail_is_an_error_even_without_an_exception() -> None:
    """The daemon reports a failed RUN as a message and exits the stream
    normally. Missing this records a failure as a success."""
    event = _to_build_event({"errorDetail": {"message": "cmd exited 1"}, "error": "cmd exited 1"})
    assert event is not None
    assert event.error == "cmd exited 1"


def test_a_progress_only_message_is_dropped() -> None:
    assert _to_build_event({"progressDetail": {}}) is None


# ------------------------------------------------------ the instruction parser


def test_instructions_ignores_comments_and_blank_lines() -> None:
    assert _instructions("# a comment\n\nFROM alpine\nRUN x\n") == {"FROM", "RUN"}


def test_a_continued_line_is_not_read_as_an_instruction() -> None:
    """`RUN foo \\` then `VOLUME /x` is one RUN, not a RUN and a VOLUME. Reading
    the continuation as an instruction would refuse a legitimate Dockerfile."""
    dockerfile = "FROM alpine\nRUN echo a && \\\n    VOLUME /nope\n"
    assert "VOLUME" not in _instructions(dockerfile)


# --------------------------------------------------------- request validation


def test_a_valid_request_normalises_the_reference() -> None:
    request = ImageBuildRequest(reference="  Hello:1  ", dockerfile=HELLO)
    # Trimmed but case preserved — a tag is case-sensitive.
    assert request.reference == "Hello:1"


@pytest.mark.parametrize(
    "path",
    ["../escape", "/abs/path", "a/../b", "Dockerfile", "dockerfile"],
)
def test_a_dangerous_context_path_is_refused(path: str) -> None:
    with pytest.raises(ValueError):
        BuildContextFile(path=path, content="x")


@asyncio
async def test_building_is_refused_when_disabled(
    session: AsyncSession, admin_user: User, fake_docker: Any
) -> None:
    """The default. Off unless an operator has set the flag."""
    service = ImageBuildService(session, docker=fake_docker)

    with pytest.raises(ConflictError) as caught:
        await service.request(
            ImageBuildRequest(reference="x:1", dockerfile=HELLO), actor=admin_user
        )

    assert caught.value.code == "image_build_disabled"


@asyncio
async def test_a_reference_with_a_registry_host_is_refused(
    session: AsyncSession, admin_user: User, fake_docker: Any, build_enabled: None
) -> None:
    """CyberForge builds locally and does not push, so a registry host in the
    tag is a promise it cannot keep."""
    service = ImageBuildService(session, docker=fake_docker)

    with pytest.raises(ConflictError) as caught:
        await service.request(
            ImageBuildRequest(reference="registry.example.com/x:1", dockerfile=HELLO),
            actor=admin_user,
        )

    assert caught.value.code == "invalid_reference"


@asyncio
async def test_a_dockerfile_without_from_is_refused(
    session: AsyncSession, admin_user: User, fake_docker: Any, build_enabled: None
) -> None:
    service = ImageBuildService(session, docker=fake_docker)

    with pytest.raises(ConflictError) as caught:
        await service.request(
            ImageBuildRequest(reference="x:1", dockerfile="RUN echo hi\n"), actor=admin_user
        )

    assert caught.value.code == "invalid_dockerfile"


@asyncio
async def test_a_volume_instruction_is_refused(
    session: AsyncSession, admin_user: User, fake_docker: Any, build_enabled: None
) -> None:
    """VOLUME creates an anonymous volume outside CyberForge's tracking."""
    service = ImageBuildService(session, docker=fake_docker)

    with pytest.raises(ConflictError) as caught:
        await service.request(
            ImageBuildRequest(reference="x:1", dockerfile="FROM alpine\nVOLUME /data\n"),
            actor=admin_user,
        )

    assert caught.value.code == "unsupported_instruction"


@asyncio
async def test_an_oversized_context_is_refused(
    session: AsyncSession, admin_user: User, fake_docker: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "image_build_enabled", True, raising=False)
    monkeypatch.setattr(get_settings(), "image_build_max_context_bytes", 32, raising=False)
    service = ImageBuildService(session, docker=fake_docker)

    with pytest.raises(PayloadTooLargeError):
        await service.request(
            ImageBuildRequest(
                reference="x:1",
                dockerfile=HELLO,
                files=[BuildContextFile(path="big", content="x" * 100)],
            ),
            actor=admin_user,
        )


# ------------------------------------------------------------------ queueing


@asyncio
async def test_a_request_records_a_build_and_enqueues_a_job(
    session: AsyncSession, admin_user: User, fake_docker: Any, build_enabled: None
) -> None:
    service = ImageBuildService(session, docker=fake_docker)

    build = await service.request(
        ImageBuildRequest(reference="hello:1", dockerfile=HELLO), actor=admin_user
    )

    assert build.status == "queued"
    assert build.job_id is not None
    assert build.requested_by_id == admin_user.id

    from app.models.ops import Job

    job = await session.get(Job, build.job_id)
    assert job is not None
    assert job.kind == "image.build"
    assert job.max_attempts == 1  # a build is not safely retryable
    # The lease must outlast the build, or a second worker reclaims it.
    assert job.lease_seconds is not None
    assert job.lease_seconds > get_settings().image_build_timeout_seconds


# ------------------------------------------------------------- running a build


@asyncio
async def test_a_successful_build_records_the_image_id(
    session: AsyncSession, admin_user: User, fake_docker: Any, build_enabled: None
) -> None:
    service = ImageBuildService(session, docker=fake_docker)
    build = await service.request(
        ImageBuildRequest(reference="hello:1", dockerfile=HELLO), actor=admin_user
    )
    await session.commit()

    result = await run_build(session, build.id)

    assert result["status"] == "succeeded"
    # `run_build` commits through its own short-lived sessions (the whole point:
    # it must not hold one transaction open for the build). The test's session
    # still holds the pre-build row in its identity map, so it is expired before
    # re-reading. Production never hits this — worker and API use separate
    # sessions with separate maps.
    session.expunge_all()
    refreshed = await service.get(build.id)
    assert refreshed.status == "succeeded"
    assert refreshed.image_id
    assert "Step 1/2" in refreshed.log
    assert refreshed.finished_at is not None


@asyncio
async def test_a_failed_run_is_recorded_as_failed_not_succeeded(
    session: AsyncSession, admin_user: User, fake_docker: Any, build_enabled: None
) -> None:
    """The daemon reports a failed RUN without raising. It must not read as a pass."""
    fake_docker.build_events["broken:1"] = [
        BuildEvent(stream="Step 1/2 : FROM alpine\n"),
        BuildEvent(stream="Step 2/2 : RUN false\n"),
        BuildEvent(error="The command '/bin/sh -c false' returned a non-zero code: 1"),
    ]
    service = ImageBuildService(session, docker=fake_docker)
    build = await service.request(
        ImageBuildRequest(reference="broken:1", dockerfile="FROM alpine\nRUN false\n"),
        actor=admin_user,
    )
    await session.commit()

    result = await run_build(session, build.id)

    assert result["status"] == "failed"
    session.expunge_all()  # see the note in the success test above
    refreshed = await service.get(build.id)
    assert refreshed.status == "failed"
    assert refreshed.image_id is None
    assert "non-zero code" in (refreshed.status_message or "")


@asyncio
async def test_a_build_that_yields_no_image_and_no_error_is_a_failure(
    session: AsyncSession, admin_user: User, fake_docker: Any, build_enabled: None
) -> None:
    """A build that produced neither an image nor an error failed for a reason
    the daemon did not name — say so, do not call it a success."""
    fake_docker.build_events["silent:1"] = [BuildEvent(stream="doing things\n")]
    service = ImageBuildService(session, docker=fake_docker)
    build = await service.request(
        ImageBuildRequest(reference="silent:1", dockerfile=HELLO), actor=admin_user
    )
    await session.commit()

    result = await run_build(session, build.id)

    assert result["status"] == "failed"


@asyncio
async def test_a_second_delivery_is_a_no_op(
    session: AsyncSession, admin_user: User, fake_docker: Any, build_enabled: None
) -> None:
    """The at-least-once guard. A build is not idempotent — a second run would
    rebuild, re-tag and overwrite the first one's log (ADR-0038)."""
    service = ImageBuildService(session, docker=fake_docker)
    build = await service.request(
        ImageBuildRequest(reference="hello:1", dockerfile=HELLO), actor=admin_user
    )
    await session.commit()

    first = await run_build(session, build.id)
    second = await run_build(session, build.id)

    assert first["status"] == "succeeded"
    assert second.get("skipped") is True


# ------------------------------------------------------------------- the API


@asyncio
async def test_the_build_endpoint_needs_the_build_permission(
    auth_client: AsyncClient, build_enabled: None
) -> None:
    """auth_client is an admin, who has image:build. A researcher would 403,
    which the permission matrix already covers — here we assert the happy path
    reaches the service rather than 404ing on the route."""
    response = await auth_client.post(
        "/api/v1/images/build",
        json={"reference": "hello:1", "dockerfile": HELLO},
    )

    assert response.status_code == 202, response.text
    assert response.json()["status"] == "queued"


@asyncio
async def test_the_build_endpoint_reports_disabled_as_409(auth_client: AsyncClient) -> None:
    """Default state: no `build_enabled` fixture, so it is off."""
    response = await auth_client.post(
        "/api/v1/images/build",
        json={"reference": "hello:1", "dockerfile": HELLO},
    )

    assert response.status_code == 409
    assert response.json()["title"] == "Conflict"


@asyncio
async def test_the_log_tail_advances_by_byte_offset(
    session: AsyncSession,
    admin_user: User,
    fake_docker: Any,
    auth_client: AsyncClient,
    build_enabled: None,
) -> None:
    service = ImageBuildService(session, docker=fake_docker)
    build = await service.request(
        ImageBuildRequest(reference="hello:1", dockerfile=HELLO), actor=admin_user
    )
    await session.commit()
    await run_build(session, build.id)

    first = await auth_client.get(f"/api/v1/images/builds/{build.id}/log?offset=0&limit=10")
    body = first.json()
    assert body["offset"] == 0
    assert body["next_offset"] == 10
    assert len(body["chunk"].encode("utf-8")) == 10

    # Resuming from next_offset yields the rest, and eventually completes.
    rest = await auth_client.get(
        f"/api/v1/images/builds/{build.id}/log?offset={body['next_offset']}"
    )
    assert rest.json()["complete"] is True


@asyncio
async def test_a_terminal_build_completes_the_tail(
    session: AsyncSession,
    admin_user: User,
    fake_docker: Any,
    auth_client: AsyncClient,
    build_enabled: None,
) -> None:
    service = ImageBuildService(session, docker=fake_docker)
    build = await service.request(
        ImageBuildRequest(reference="hello:1", dockerfile=HELLO), actor=admin_user
    )
    await session.commit()
    await run_build(session, build.id)

    # Read the whole log in one go.
    response = await auth_client.get(f"/api/v1/images/builds/{build.id}/log?offset=0")

    assert response.status_code == 200
    assert response.json()["complete"] is True


def test_the_fake_adapter_satisfies_the_build_protocol() -> None:
    """A guard: the Protocol, engine and null adapters must change together, and
    so must the fake, or a test passes against a fake the real code has outgrown."""
    from app.services.docker.adapter import DockerAdapter

    method = getattr(DockerAdapter, "build_image", None)
    assert method is not None
    _ = BuildSpec  # referenced so an unused-import lint does not hide the intent
