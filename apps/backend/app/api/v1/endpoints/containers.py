# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Container, image and volume endpoints (Docker engine passthrough)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import (
    ContainerServiceDep,
    CurrentUser,
    ImageBuildServiceDep,
    RegistryServiceDep,
    RequestCtx,
    require,
)
from app.core.permissions import Permission
from app.schemas.common import MessageResponse
from app.schemas.container import (
    ContainerActionRequest,
    ContainerDetail,
    ContainerExecRequest,
    ContainerExecResponse,
    ContainerLogsResponse,
    ContainerStats,
    ContainerSummary,
    DockerInfoResponse,
    ImagePullRequest,
    ImageSummary,
    PruneResponse,
    RegistrySearchResponse,
    RegistryTagsResponse,
    VolumeSummary,
)
from app.schemas.image import (
    ImageBuildDetailResponse,
    ImageBuildLogResponse,
    ImageBuildRequest,
    ImageBuildResponse,
)

router = APIRouter(tags=["Containers"])


def _build_dict(build: Any) -> dict[str, Any]:
    """Shared serialiser so a build looks the same on every route."""
    return {
        "id": str(build.id),
        "reference": build.reference,
        "status": build.status,
        "status_message": build.status_message,
        "image_id": build.image_id,
        "size_bytes": build.size_bytes,
        "job_id": str(build.job_id) if build.job_id else None,
        "requested_by_id": str(build.requested_by_id) if build.requested_by_id else None,
        "started_at": build.started_at,
        "finished_at": build.finished_at,
        "duration_ms": build.duration_ms,
        "created_at": build.created_at,
        "log_bytes": build.log_bytes,
    }


# ================================================================ engine


@router.get(
    "/docker/info",
    response_model=DockerInfoResponse,
    summary="Docker engine status",
    description=(
        "Reports engine availability and inventory. `available: false` is a normal, expected "
        "state — CyberForge runs without Docker and the UI renders an explicit empty state "
        "rather than an error (ADR-0008)."
    ),
)
async def docker_info(containers: ContainerServiceDep, user: CurrentUser) -> DockerInfoResponse:
    return DockerInfoResponse.model_validate(await containers.engine_info())


@router.post(
    "/docker/prune/{resource}",
    response_model=PruneResponse,
    summary="Prune unused Docker resources",
    description=(
        "Reclaims space by removing **unused** containers, images, volumes or networks.\n\n"
        "Note this is engine-wide, not limited to CyberForge-managed objects — Docker's prune "
        "API offers no label filter for every resource type. Administrator only, and audited."
    ),
)
async def prune(
    resource: str,
    containers: ContainerServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.SYSTEM_MANAGE))],
) -> PruneResponse:
    return PruneResponse.model_validate(
        await containers.prune(resource, actor=user, request=request_ctx)
    )


# ============================================================= containers


@router.get(
    "/containers",
    response_model=list[ContainerSummary],
    summary="List containers",
    description=(
        "Every container visible to the engine, annotated with the CyberForge lab that owns it "
        "(when any). Use `managed_only=true` to see just CyberForge-created containers."
    ),
)
async def list_containers(
    containers: ContainerServiceDep,
    _: Annotated[Any, Depends(require(Permission.CONTAINER_READ))],
    all_containers: bool = Query(True, alias="all"),
    managed_only: bool = False,
    lab_id: uuid.UUID | None = None,
) -> list[ContainerSummary]:
    results = await containers.list_containers(
        all_containers=all_containers, managed_only=managed_only, lab_id=lab_id
    )
    return [ContainerSummary.model_validate(item) for item in results]


@router.get(
    "/containers/{container_id}",
    response_model=ContainerDetail,
    summary="Get a container",
    description="Environment values whose names look credential-like are masked in the response.",
)
async def get_container(
    container_id: str,
    containers: ContainerServiceDep,
    _: Annotated[Any, Depends(require(Permission.CONTAINER_READ))],
) -> ContainerDetail:
    return ContainerDetail.model_validate(await containers.get_container(container_id))


@router.get(
    "/containers/{container_id}/logs",
    response_model=ContainerLogsResponse,
    summary="Container logs",
)
async def container_logs(
    container_id: str,
    containers: ContainerServiceDep,
    _: Annotated[Any, Depends(require(Permission.CONTAINER_LOGS))],
    tail: int = Query(200, ge=1, le=5000),
    since: datetime | None = None,
    timestamps: bool = False,
) -> ContainerLogsResponse:
    return ContainerLogsResponse.model_validate(
        await containers.logs(container_id, tail=tail, since=since, timestamps=timestamps)
    )


@router.get(
    "/containers/{container_id}/stats",
    response_model=ContainerStats,
    summary="Container resource usage",
)
async def container_stats(
    container_id: str,
    containers: ContainerServiceDep,
    _: Annotated[Any, Depends(require(Permission.CONTAINER_READ))],
) -> ContainerStats:
    return ContainerStats.model_validate(await containers.stats(container_id))


@router.post(
    "/containers/{container_id}/start",
    response_model=ContainerDetail,
    summary="Start a container",
)
async def start_container(
    container_id: str,
    containers: ContainerServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.CONTAINER_CONTROL))],
) -> ContainerDetail:
    return ContainerDetail.model_validate(
        await containers.start(container_id, actor=user, request=request_ctx)
    )


@router.post(
    "/containers/{container_id}/stop",
    response_model=ContainerDetail,
    summary="Stop a container",
)
async def stop_container(
    container_id: str,
    containers: ContainerServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.CONTAINER_CONTROL))],
    payload: ContainerActionRequest | None = None,
) -> ContainerDetail:
    return ContainerDetail.model_validate(
        await containers.stop(
            container_id,
            actor=user,
            timeout=payload.timeout_seconds if payload else 10,
            request=request_ctx,
        )
    )


@router.post(
    "/containers/{container_id}/restart",
    response_model=ContainerDetail,
    summary="Restart a container",
)
async def restart_container(
    container_id: str,
    containers: ContainerServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.CONTAINER_CONTROL))],
    payload: ContainerActionRequest | None = None,
) -> ContainerDetail:
    return ContainerDetail.model_validate(
        await containers.restart(
            container_id,
            actor=user,
            timeout=payload.timeout_seconds if payload else 10,
            request=request_ctx,
        )
    )


@router.delete(
    "/containers/{container_id}",
    response_model=MessageResponse,
    summary="Remove a container",
)
async def remove_container(
    container_id: str,
    containers: ContainerServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.CONTAINER_CONTROL))],
    force: bool = False,
    volumes: bool = False,
) -> MessageResponse:
    await containers.remove(
        container_id, actor=user, force=force, volumes=volumes, request=request_ctx
    )
    return MessageResponse(message="Container removed")


@router.post(
    "/containers/{container_id}/exec",
    response_model=ContainerExecResponse,
    summary="Run a command in a container",
    description=(
        "Runs a **single non-interactive** command and returns its captured output "
        "(ADR-0023).\n\n"
        "This is remote code execution inside a lab container, so it is:\n"
        "- disabled unless `CYBERFORGE_DOCKER_EXEC_ENABLED=true`,\n"
        "- restricted to administrators,\n"
        "- fully audited including the command line.\n\n"
        "Interactive TTY streaming over WebSocket is **not implemented in v1** — the contract "
        "is documented in `docs/API.md` but deliberately unbuilt rather than half-built."
    ),
    responses={409: {"description": "Command execution is disabled by configuration."}},
)
async def exec_in_container(
    container_id: str,
    payload: ContainerExecRequest,
    containers: ContainerServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.CONTAINER_EXEC))],
) -> ContainerExecResponse:
    return ContainerExecResponse.model_validate(
        await containers.exec_command(container_id, payload, actor=user, request=request_ctx)
    )


# ================================================================= images


@router.get("/images", response_model=list[ImageSummary], summary="List images")
async def list_images(
    containers: ContainerServiceDep,
    _: Annotated[Any, Depends(require(Permission.IMAGE_READ))],
) -> list[ImageSummary]:
    return [ImageSummary.model_validate(image) for image in await containers.list_images()]


@router.post("/images/pull", response_model=ImageSummary, summary="Pull an image")
async def pull_image(
    payload: ImagePullRequest,
    containers: ContainerServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.IMAGE_WRITE))],
) -> ImageSummary:
    return ImageSummary.model_validate(
        await containers.pull_image(payload.reference, actor=user, request=request_ctx)
    )


@router.get(
    "/images/search",
    response_model=RegistrySearchResponse,
    summary="Search the public registry",
    description=(
        "Find an image without leaving CyberForge.\n\n"
        "Declared **before** `/images/{image_id}` so the literal path wins over "
        "the parameterised one.\n\n"
        "`reachable: false` with an empty list means the registry could not be "
        "contacted — an expected state for an offline or air-gapped install, "
        "not an error. Disable entirely with "
        "`CYBERFORGE_REGISTRY_SEARCH_ENABLED=false`."
    ),
)
async def search_images(
    registry: RegistryServiceDep,
    _: Annotated[Any, Depends(require(Permission.IMAGE_READ))],
    q: str = Query(..., min_length=1, max_length=120, description="Search text."),
    limit: int = Query(25, ge=1, le=50),
) -> RegistrySearchResponse:
    return RegistrySearchResponse.model_validate(await registry.search(q, limit=limit))


@router.get(
    "/images/tags",
    response_model=RegistryTagsResponse,
    summary="List a repository's tags",
    description="A bare name is treated as an official image (`alpine` → `library/alpine`).",
)
async def list_image_tags(
    registry: RegistryServiceDep,
    _: Annotated[Any, Depends(require(Permission.IMAGE_READ))],
    repository: str = Query(..., min_length=1, max_length=200),
    limit: int = Query(50, ge=1, le=100),
) -> RegistryTagsResponse:
    return RegistryTagsResponse.model_validate(await registry.tags(repository, limit=limit))


# ---------------------------------------------------------------- image build
#
# Every route here is declared before `/images/{image_id}`, so a literal path
# is never captured as an id.


@router.post(
    "/images/build",
    response_model=ImageBuildResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Build an image from a Dockerfile",
    description=(
        "Queues a build and returns immediately — a build takes minutes, and "
        "holding the request open for it would tie up a connection and time out "
        "at the proxy.\n\n"
        "**This is the most privileged operation the platform offers.** A `RUN` "
        "instruction executes as root on the Docker daemon's host, which is more "
        "privilege than any lab container has. It therefore requires "
        "`CYBERFORGE_IMAGE_BUILD_ENABLED=1`, the `image:build` permission "
        "(instructor and above, deliberately not researcher), and it writes an "
        "audit record (ADR-0054).\n\n"
        "There is no directory build context — a `build: ./app` path is on the "
        "author's machine, not the server. Send files inline instead.\n\n"
        "Follow progress with `GET /images/builds/{id}/log?offset=`."
    ),
    responses={409: {"description": "Building is disabled, or the request is not buildable."}},
)
async def build_image(
    payload: ImageBuildRequest,
    builds: ImageBuildServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.IMAGE_BUILD))],
) -> ImageBuildResponse:
    build = await builds.request(payload, actor=user, request=request_ctx)
    return ImageBuildResponse.model_validate(_build_dict(build))


@router.get(
    "/images/builds",
    response_model=list[ImageBuildResponse],
    summary="List recent image builds",
)
async def list_image_builds(
    builds: ImageBuildServiceDep,
    _: Annotated[Any, Depends(require(Permission.IMAGE_READ))],
    limit: int = Query(50, ge=1, le=200),
) -> list[ImageBuildResponse]:
    return [
        ImageBuildResponse.model_validate(_build_dict(b))
        for b in await builds.list_recent(limit=limit)
    ]


@router.get(
    "/images/builds/{build_id}",
    response_model=ImageBuildDetailResponse,
    summary="Get one image build",
)
async def get_image_build(
    build_id: uuid.UUID,
    builds: ImageBuildServiceDep,
    _: Annotated[Any, Depends(require(Permission.IMAGE_READ))],
) -> ImageBuildDetailResponse:
    build = await builds.get(build_id)
    return ImageBuildDetailResponse.model_validate(
        {**_build_dict(build), "dockerfile": build.dockerfile, "build_args": build.build_args}
    )


@router.get(
    "/images/builds/{build_id}/log",
    response_model=ImageBuildLogResponse,
    summary="Tail a build log from a byte offset",
    description=(
        "Returns the log from `offset` onward. Poll with the returned "
        "`next_offset` until `complete` is true.\n\n"
        "Offsets rather than line numbers: the log is appended to while being "
        "read, and a line cursor breaks the moment a partial line is flushed."
    ),
)
async def get_image_build_log(
    build_id: uuid.UUID,
    builds: ImageBuildServiceDep,
    _: Annotated[Any, Depends(require(Permission.IMAGE_READ))],
    offset: int = Query(0, ge=0, description="Byte offset to read from."),
    limit: int = Query(64_000, ge=1, le=1_000_000, description="Maximum bytes to return."),
) -> ImageBuildLogResponse:
    build = await builds.get(build_id)
    raw = (build.log or "").encode("utf-8")
    start = min(offset, len(raw))
    chunk = raw[start : start + limit]
    return ImageBuildLogResponse.model_validate(
        {
            "build_id": str(build.id),
            "status": build.status,
            "offset": start,
            "next_offset": start + len(chunk),
            # `errors="replace"` because a slice can land mid-codepoint: the log
            # is sliced by bytes and container output is arbitrary.
            "chunk": chunk.decode("utf-8", errors="replace"),
            "complete": build.is_terminal and start + len(chunk) >= len(raw),
        }
    )


@router.delete("/images/{image_id}", response_model=MessageResponse, summary="Remove an image")
async def remove_image(
    image_id: str,
    containers: ContainerServiceDep,
    _: Annotated[Any, Depends(require(Permission.IMAGE_WRITE))],
    force: bool = False,
) -> MessageResponse:
    await containers.remove_image(image_id, force=force)
    return MessageResponse(message="Image removed")


# ================================================================ volumes


@router.get("/volumes", response_model=list[VolumeSummary], summary="List volumes")
async def list_volumes(
    containers: ContainerServiceDep,
    _: Annotated[Any, Depends(require(Permission.VOLUME_READ))],
    managed_only: bool = False,
) -> list[VolumeSummary]:
    return [
        VolumeSummary.model_validate(volume)
        for volume in await containers.list_volumes(managed_only=managed_only)
    ]


@router.delete("/volumes/{name}", response_model=MessageResponse, summary="Remove a volume")
async def remove_volume(
    name: str,
    containers: ContainerServiceDep,
    _: Annotated[Any, Depends(require(Permission.VOLUME_WRITE))],
    force: bool = False,
) -> MessageResponse:
    await containers.remove_volume(name, force=force)
    return MessageResponse(message="Volume removed")
