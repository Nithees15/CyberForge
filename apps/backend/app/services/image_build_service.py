# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Building a container image from a Dockerfile written in the browser.

Until this existed, every image had to come from a registry: `_ensure_image`
pulls if missing and that was the whole story. Authoring a challenge meant
dropping to a terminal, which put the platform's central task out of reach of
anyone who did not already know Docker.

**This is the most privileged thing the platform can be asked to do.** A `RUN`
instruction executes as root on the Docker daemon's host — strictly more
privilege than any lab container, which runs under `cap_drop: ALL`. So it is
gated three ways, deliberately redundantly (ADR-0054):

* `image_build_enabled`, off by default, an operator decision;
* the `image:build` permission, granted to instructors and above but *not* to
  researchers, who can already run anything they like inside a confined lab;
* an audit record naming who asked and for what.

There is no directory build context. A `build: ./app` in someone's compose file
refers to a path on *their* machine; accepting it would be a promise the server
cannot keep. Files arrive inline, so what is built is exactly what was
submitted, and reviewable as such.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.errors import ConflictError, NotFoundError, PayloadTooLargeError
from app.core.logging import get_logger
from app.db.base import utcnow
from app.models.enums import AuditAction
from app.models.ops import ImageBuild
from app.models.user import User
from app.schemas.image import ImageBuildRequest
from app.services.audit_service import EventRecorder, RequestContext
from app.services.docker import DockerAdapter, get_docker
from app.services.jobs import enqueue

logger = get_logger(__name__)

#: A tag CyberForge will build. Repository lowercase (Docker's own rule), tag
#: case-sensitive (also Docker's), and the tag is mandatory — an untagged build
#: becomes `latest`, which is the least useful thing to hand a learner.
_REFERENCE_RE = re.compile(r"^[a-z0-9][a-z0-9._/-]{0,180}:[A-Za-z0-9][A-Za-z0-9._-]{0,60}$")

#: Instructions refused outright. Each grants the *built image* a capability
#: the platform's isolation model assumes no image has.
_REFUSED_INSTRUCTIONS: dict[str, str] = {
    "VOLUME": (
        "VOLUME creates an anonymous volume outside CyberForge's tracking, so it "
        "is never cleaned up. Declare volumes on the service instead."
    ),
    "ONBUILD": (
        "ONBUILD defers instructions to whoever builds FROM this image, so "
        "reviewing this Dockerfile would not tell you what eventually runs."
    ),
}


class ImageBuildService:
    """Queues, tracks and reports Dockerfile builds."""

    def __init__(
        self,
        session: AsyncSession,
        docker: DockerAdapter | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.docker = docker or get_docker()
        self.events = EventRecorder(session)

    # ------------------------------------------------------------------ read
    async def get(self, build_id: uuid.UUID) -> ImageBuild:
        build = await self.session.get(ImageBuild, build_id)
        if build is None:
            raise NotFoundError("Image build", build_id)
        return build

    async def list_recent(self, *, limit: int = 50) -> list[ImageBuild]:
        result = await self.session.execute(
            sa.select(ImageBuild).order_by(ImageBuild.created_at.desc()).limit(limit)
        )
        return list(result.scalars().all())

    # --------------------------------------------------------------- create
    async def request(
        self,
        payload: ImageBuildRequest,
        *,
        actor: User,
        request: RequestContext | None = None,
    ) -> ImageBuild:
        """Validate, record and enqueue a build.

        Validation happens *here* rather than in the handler so a bad Dockerfile
        fails at the API with a 4xx the author can read, instead of becoming a
        queued job that fails minutes later in a log.
        """
        self._require_enabled()
        self._validate(payload)

        build = ImageBuild(
            reference=payload.reference,
            dockerfile=payload.dockerfile,
            build_context=[entry.model_dump() for entry in payload.files],
            build_args=payload.build_args,
            status="queued",
            requested_by_id=actor.id,
        )
        self.session.add(build)
        await self.session.flush()

        job = await enqueue(
            self.session,
            "image.build",
            {"build_id": str(build.id)},
            max_attempts=1,  # see the handler: a build is not safely retryable
            # The job's lease must outlast the build, or a second worker
            # reclaims it and starts a duplicate (ADR-0053).
            lease_seconds=self.settings.image_build_timeout_seconds + 60,
            requested_by_id=actor.id,
            request_id=request.request_id if request else None,
        )
        build.job_id = job.id if job else None

        await self.events.emit(
            action=AuditAction.IMAGE_BUILT,
            verb="requested a build of",
            summary=f"{actor.display_name} requested a build of image '{build.reference}'",
            actor=actor,
            resource_type="image_build",
            resource_id=build.id,
            resource_label=build.reference,
            icon="hammer",
            # Elevated on purpose: this is the platform's most privileged
            # operation and the audit trail should read that way.
            severity="warning",
            context={
                "reference": build.reference,
                "dockerfile_bytes": len(payload.dockerfile.encode("utf-8")),
                "file_count": len(payload.files),
            },
            request=request,
        )
        return build

    def _require_enabled(self) -> None:
        if not self.settings.image_build_enabled:
            raise ConflictError(
                "Image building is disabled on this server. A build runs `RUN` "
                "instructions as root on the Docker host, so it is off unless an "
                "operator sets CYBERFORGE_IMAGE_BUILD_ENABLED=1.",
                code="image_build_disabled",
            )

    def _validate(self, payload: ImageBuildRequest) -> None:
        if not _REFERENCE_RE.match(payload.reference):
            raise ConflictError(
                f"'{payload.reference}' is not a tag this server will build. Use "
                "`name:tag`, with a lowercase name and an explicit tag.",
                code="invalid_reference",
            )
        if _has_registry_host(payload.reference):
            # A registry host in the tag implies the image will be pushed there.
            # It will not be — CyberForge builds locally and has no push
            # capability — so accepting the reference would be a promise it
            # cannot keep, and the author would find out only when the pull
            # from that registry failed for someone else.
            raise ConflictError(
                f"'{payload.reference}' names a registry host. CyberForge builds "
                "locally and never pushes, so the image would not end up there. "
                "Use a bare `name:tag`.",
                code="invalid_reference",
            )

        total = len(payload.dockerfile.encode("utf-8")) + sum(
            len(entry.content.encode("utf-8")) for entry in payload.files
        )
        if total > self.settings.image_build_max_context_bytes:
            raise PayloadTooLargeError(
                f"The build context is {total} bytes, over the "
                f"{self.settings.image_build_max_context_bytes} byte limit."
            )

        instructions = _instructions(payload.dockerfile)
        if "FROM" not in instructions:
            raise ConflictError(
                "The Dockerfile has no FROM instruction, so there is no base image to build on.",
                code="invalid_dockerfile",
            )
        for name, reason in _REFUSED_INSTRUCTIONS.items():
            if name in instructions:
                raise ConflictError(
                    f"{name} is not supported. {reason}", code="unsupported_instruction"
                )


def _has_registry_host(reference: str) -> bool:
    """Docker's own heuristic: the first path segment is a host if it looks like one.

    `alpine/git:1` is a namespaced repository; `registry.example.com/x:1` and
    `localhost:5000/x:1` are hosts. The distinguishing feature is a dot or a
    colon in that first segment — the same rule the daemon applies, so this
    agrees with what Docker would have done.
    """
    head = reference.split("/", 1)[0] if "/" in reference else ""
    return "." in head or ":" in head


def _instructions(dockerfile: str) -> set[str]:
    """The set of instruction keywords used, ignoring comments and continuations.

    Line continuations matter: `RUN foo \\\n VOLUME /x` has one instruction, not
    two, and treating the second line as an instruction would refuse a
    legitimate Dockerfile.
    """
    found: set[str] = set()
    continuing = False
    for raw in dockerfile.splitlines():
        line = raw.strip()
        was_continuing = continuing
        continuing = line.endswith("\\")
        if was_continuing or not line or line.startswith("#"):
            continue
        keyword = line.split(maxsplit=1)[0].upper()
        if keyword.isalpha():
            found.add(keyword)
    return found


async def run_build(session: AsyncSession, build_id: uuid.UUID) -> dict[str, Any]:
    """Drive one build to completion. Called by the `image.build` job handler.

    Deliberately **not** a method: it owns its own short transactions rather
    than participating in the caller's, which is the whole point. A build can
    run for twenty minutes and `db_pool_size` is 5 — holding one transaction
    open for its duration takes a fifth of the pool out of service for the
    duration.
    """
    from app.db.session import session_scope  # noqa: PLC0415 — avoids a cycle

    settings = get_settings()
    docker = get_docker()

    async with session_scope() as scope:
        build = await scope.get(ImageBuild, build_id)
        if build is None:
            return {"skipped": True, "reason": "the build row no longer exists"}
        # The at-least-once guard. The queue can deliver a job twice; a build is
        # not idempotent — the second run would rebuild, re-tag, and overwrite
        # the log of the first. Anything but `queued` means someone got here
        # first (ADR-0038).
        if build.status != "queued":
            return {"skipped": True, "status": build.status}

        build.status = "running"
        build.started_at = utcnow()
        spec = _spec_from(build, settings)

    log_parts: list[str] = []
    pending: list[str] = []
    image_id: str | None = None
    error: str | None = None
    truncated = False

    async def flush() -> None:
        """Append buffered log to the row in its own short transaction."""
        if not pending:
            return
        chunk = "".join(pending)
        pending.clear()
        async with session_scope() as scope:
            row = await scope.get(ImageBuild, build_id)
            if row is not None:
                row.log = (row.log or "") + chunk

    try:
        async for event in docker.build_image(spec):
            if event.error:
                error = event.error
                pending.append(f"\n{event.error}\n")
                continue
            if event.image_id:
                image_id = event.image_id
                continue
            if event.stream:
                if sum(len(p) for p in log_parts) < settings.image_build_max_log_bytes:
                    log_parts.append(event.stream)
                    pending.append(event.stream)
                elif not truncated:
                    truncated = True
                    pending.append(
                        f"\n… log truncated at {settings.image_build_max_log_bytes} bytes …\n"
                    )
                # Flush roughly every 64 KiB rather than per line: one
                # transaction per log line would be thousands of round trips.
                if sum(len(p) for p in pending) > 64 * 1024:
                    await flush()
    except Exception as exc:  # noqa: BLE001 — recorded on the row, not raised
        error = str(exc)
        pending.append(f"\n{exc}\n")

    await flush()

    async with session_scope() as scope:
        row = await scope.get(ImageBuild, build_id)
        if row is None:
            return {"skipped": True, "reason": "the build row was deleted mid-build"}

        row.finished_at = utcnow()
        if row.started_at:
            row.duration_ms = int((row.finished_at - row.started_at).total_seconds() * 1000)

        if error or not image_id:
            row.status = "failed"
            # A build that produced no image and no error message failed for a
            # reason the daemon did not name; say that rather than "succeeded".
            row.status_message = (error or "The build produced no image and no error.")[:1000]
            logger.warning("image_build_failed", build_id=str(build_id), error=row.status_message)
            return {"build_id": str(build_id), "status": "failed", "error": row.status_message}

        row.status = "succeeded"
        row.image_id = image_id
        row.status_message = None
        info = next(
            (i for i in await docker.list_images() if i.id == image_id),
            None,
        )
        row.size_bytes = info.size_bytes if info else 0
        logger.info("image_build_succeeded", build_id=str(build_id), image_id=image_id)
        return {"build_id": str(build_id), "status": "succeeded", "image_id": image_id}


def _spec_from(build: ImageBuild, settings: Settings) -> Any:
    from app.services.docker.adapter import BuildSpec  # noqa: PLC0415

    return BuildSpec(
        reference=build.reference,
        dockerfile=build.dockerfile,
        files=[
            {"path": str(e.get("path", "")), "content": str(e.get("content", ""))}
            for e in build.build_context or []
        ],
        build_args=dict(build.build_args or {}),
        # Labelled like everything else CyberForge creates, so a built image is
        # distinguishable from a pulled one and reconcilable.
        labels={
            f"{settings.docker_label_namespace}.managed": "true",
            f"{settings.docker_label_namespace}.build-id": str(build.id),
        },
        timeout_seconds=settings.image_build_timeout_seconds,
    )
