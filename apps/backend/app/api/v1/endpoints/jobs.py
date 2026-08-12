# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Background job queue: inspection and control.

The queue is PostgreSQL-backed rather than broker-backed (see
``app/models/ops.py``), so these endpoints read the same table the worker
claims from — what you see here is the real queue state, not a cached view.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Query, status

from app.api.deps import DbSession, Pagination, RequestCtx, ScannerServiceDep, require
from app.core.errors import ConflictError, NotFoundError
from app.core.pagination import Page
from app.core.permissions import Permission
from app.db.base import utcnow
from app.models.ops import ImageScan, Job
from app.schemas.common import MessageResponse, PageResponse
from app.schemas.enterprise import (
    ImageScanRequest,
    ImageScanResponse,
    JobQueueStats,
    JobResponse,
)
from app.services.audit_service import AuditService
from app.services.jobs import enqueue, get_worker, queue_stats, registered_kinds

router = APIRouter(tags=["Operations"])


def _job_dict(job: Job) -> dict[str, Any]:
    return {
        "id": str(job.id),
        "kind": job.kind,
        "status": job.status,
        "priority": job.priority,
        "attempts": job.attempts,
        "max_attempts": job.max_attempts,
        "run_after": job.run_after,
        "started_at": job.started_at,
        "finished_at": job.finished_at,
        "duration_ms": job.duration_ms,
        "last_error": job.last_error,
        "result": job.result or {},
        "created_at": job.created_at,
    }


def _scan_dict(scan: ImageScan) -> dict[str, Any]:
    return {
        "id": str(scan.id),
        "reference": scan.reference,
        "digest": scan.digest,
        "scanner": scan.scanner,
        "status": scan.status,
        "status_message": scan.status_message,
        "critical_count": scan.critical_count,
        "high_count": scan.high_count,
        "medium_count": scan.medium_count,
        "low_count": scan.low_count,
        "unknown_count": scan.unknown_count,
        "total_count": scan.total_count,
        "worst_severity": scan.worst_severity,
        "vulnerabilities": list(scan.vulnerabilities or []),
        "scanned_at": scan.scanned_at,
        "created_at": scan.created_at,
    }


# --------------------------------------------------------------------- jobs


@router.get("/jobs/stats", response_model=JobQueueStats, summary="Queue statistics")
async def job_stats(
    session: DbSession,
    _: Annotated[Any, Depends(require(Permission.JOB_READ))],
) -> JobQueueStats:
    counts = await queue_stats(session)
    return JobQueueStats(
        pending=counts.get("pending", 0),
        running=counts.get("running", 0),
        succeeded=counts.get("succeeded", 0),
        failed=counts.get("failed", 0),
        dead=counts.get("dead", 0),
        cancelled=counts.get("cancelled", 0),
        registered_kinds=registered_kinds(),
        worker_running=get_worker().is_running,
    )


@router.get("/jobs", response_model=PageResponse[JobResponse], summary="List jobs")
async def list_jobs(
    session: DbSession,
    params: Pagination,
    _: Annotated[Any, Depends(require(Permission.JOB_READ))],
    job_status: str | None = Query(None, alias="status"),
    kind: str | None = None,
) -> PageResponse[JobResponse]:
    conditions = []
    if job_status:
        conditions.append(Job.status == job_status)
    if kind:
        conditions.append(Job.kind == kind)

    total = await session.execute(sa.select(sa.func.count()).select_from(Job).where(*conditions))
    rows = await session.execute(
        sa.select(Job)
        .where(*conditions)
        .order_by(Job.created_at.desc())
        .offset(params.offset)
        .limit(params.limit)
    )
    jobs = list(rows.unique().scalars().all())
    page: Page[Job] = Page(
        items=jobs,
        total=int(total.scalar_one()),
        page=params.page,
        page_size=params.page_size,
    )
    return PageResponse.from_page(page, [JobResponse.model_validate(_job_dict(j)) for j in jobs])


@router.get("/jobs/{job_id}", response_model=JobResponse, summary="Get a job")
async def get_job(
    job_id: uuid.UUID,
    session: DbSession,
    _: Annotated[Any, Depends(require(Permission.JOB_READ))],
) -> JobResponse:
    job = await session.get(Job, job_id)
    if job is None:
        raise NotFoundError("Job", job_id)
    return JobResponse.model_validate(_job_dict(job))


@router.post(
    "/jobs/{job_id}/retry",
    response_model=JobResponse,
    summary="Retry a failed job",
    description=(
        "Resets a `failed` or `dead` job to `pending` and clears its attempt counter. "
        "A job that is still pending or running cannot be retried."
    ),
)
async def retry_job(
    job_id: uuid.UUID,
    session: DbSession,
    request_ctx: RequestCtx,
    actor: Annotated[Any, Depends(require(Permission.JOB_MANAGE))],
) -> JobResponse:
    job = await session.get(Job, job_id)
    if job is None:
        raise NotFoundError("Job", job_id)
    if job.status not in {"failed", "dead", "cancelled"}:
        raise ConflictError(f"A job in status '{job.status}' cannot be retried")

    job.status = "pending"
    job.attempts = 0
    job.run_after = utcnow()
    job.locked_by = None
    job.locked_at = None
    job.lease_expires_at = None
    job.last_error = None
    await session.flush()

    await AuditService(session).record(
        "job.retried",
        actor=actor,
        resource_type="job",
        resource_id=job.id,
        resource_label=job.kind,
        message=f"Job '{job.kind}' re-queued",
        request=request_ctx,
    )
    return JobResponse.model_validate(_job_dict(job))


@router.post("/jobs/{job_id}/cancel", response_model=JobResponse, summary="Cancel a pending job")
async def cancel_job(
    job_id: uuid.UUID,
    session: DbSession,
    _: Annotated[Any, Depends(require(Permission.JOB_MANAGE))],
) -> JobResponse:
    job = await session.get(Job, job_id)
    if job is None:
        raise NotFoundError("Job", job_id)
    if job.status != "pending":
        raise ConflictError(
            f"Only pending jobs can be cancelled; this one is '{job.status}'. "
            "A running job finishes its current attempt."
        )
    job.status = "cancelled"
    job.finished_at = utcnow()
    await session.flush()
    return JobResponse.model_validate(_job_dict(job))


# -------------------------------------------------------------- image scans


@router.get(
    "/scans",
    response_model=list[ImageScanResponse],
    summary="Recent image scans",
)
async def list_scans(
    session: DbSession,
    _: Annotated[Any, Depends(require(Permission.SCAN_READ))],
    reference: str | None = None,
    limit: int = 50,
) -> list[ImageScanResponse]:
    statement = sa.select(ImageScan).order_by(ImageScan.created_at.desc()).limit(min(limit, 200))
    if reference:
        statement = statement.where(ImageScan.reference == reference)
    result = await session.execute(statement)
    return [
        ImageScanResponse.model_validate(_scan_dict(s)) for s in result.unique().scalars().all()
    ]


@router.post(
    "/scans",
    response_model=ImageScanResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Scan a container image",
    description=(
        "Runs the configured scanner (Trivy by default) against an image reference.\n\n"
        "A fresh cached result is reused unless `force` is set — scanning is slow and the "
        "answer does not change for the same digest. When no scanner is installed the "
        "result is recorded with status `unavailable` rather than failing the request, so "
        "scanning stays advisory unless a blocking severity is configured."
    ),
)
async def scan_image(
    payload: ImageScanRequest,
    scanner: ScannerServiceDep,
    _: Annotated[Any, Depends(require(Permission.SCAN_RUN))],
) -> ImageScanResponse:
    scan = await scanner.scan(payload.reference, force=payload.force)
    return ImageScanResponse.model_validate(_scan_dict(scan))


@router.post(
    "/scans/async",
    response_model=MessageResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Queue an image scan",
    description="Returns immediately. Poll `/scans?reference=…` for the result.",
)
async def scan_image_async(
    payload: ImageScanRequest,
    session: DbSession,
    actor: Annotated[Any, Depends(require(Permission.SCAN_RUN))],
) -> MessageResponse:
    job = await enqueue(
        session,
        "image.scan",
        {"reference": payload.reference, "force": payload.force},
        requested_by_id=actor.id,
        dedupe_key=f"image-scan:{payload.reference}",
    )
    if job is None:
        return MessageResponse(
            message="A scan for this image is already queued",
            detail="Duplicate scans are collapsed by the queue.",
        )
    return MessageResponse(
        message=f"Scan queued for {payload.reference}",
        detail=f"Job {job.id}",
    )
