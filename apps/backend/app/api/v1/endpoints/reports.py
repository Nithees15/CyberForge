# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Reporting endpoints."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.deps import Pagination, ReportServiceDep, RequestCtx, require
from app.core.errors import ConflictError
from app.core.permissions import Permission
from app.models.enums import ReportFormat
from app.schemas.common import MessageResponse, PageResponse
from app.schemas.report import ReportCreateRequest, ReportDetailResponse, ReportResponse
from app.services.report_service import CONTENT_TYPES, FILE_EXTENSIONS

router = APIRouter(prefix="/reports", tags=["Reports"])


def _report_dict(report: Any) -> dict[str, Any]:
    return {
        **report.to_dict(),
        "id": str(report.id),
        "lab_id": str(report.lab_id) if report.lab_id else None,
        "generated_by_id": str(report.generated_by_id) if report.generated_by_id else None,
        "storage_object_id": str(report.storage_object_id) if report.storage_object_id else None,
        "has_inline_preview": report.has_inline_preview,
    }


@router.get("", response_model=PageResponse[ReportResponse], summary="List reports")
async def list_reports(
    reports: ReportServiceDep,
    params: Pagination,
    _: Annotated[Any, Depends(require(Permission.REPORT_READ))],
    kind: str | None = None,
    lab_id: uuid.UUID | None = None,
) -> PageResponse[ReportResponse]:
    page = await reports.repo.paginate(params, kind=kind, lab_id=lab_id)
    return PageResponse.from_page(
        page, [ReportResponse.model_validate(_report_dict(r)) for r in page.items]
    )


@router.post(
    "",
    response_model=ReportDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Generate a report",
    description=(
        "Builds a report in Markdown, HTML or JSON.\n\n"
        "All three formats are rendered from one intermediate document model (ADR-0019), so "
        "their content can never disagree. HTML output is fully self-contained — CSS is inlined "
        "and no external asset is referenced, so an exported report opens correctly offline.\n\n"
        "Available kinds: `lab_summary`, `system_status`, `audit_trail`, `resource_usage`, "
        "`snapshot_inventory`, `full_export`."
    ),
)
async def create_report(
    payload: ReportCreateRequest,
    reports: ReportServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.REPORT_CREATE))],
) -> ReportDetailResponse:
    report, rendered = await reports.generate(payload, actor=user, request=request_ctx)
    return ReportDetailResponse.model_validate(
        {**_report_dict(report), "parameters": report.parameters, "rendered": rendered}
    )


@router.get("/{report_id}", response_model=ReportDetailResponse, summary="Get a report")
async def get_report(
    report_id: uuid.UUID,
    reports: ReportServiceDep,
    _: Annotated[Any, Depends(require(Permission.REPORT_READ))],
) -> ReportDetailResponse:
    report = await reports.get(report_id)
    return ReportDetailResponse.model_validate(
        {**_report_dict(report), "parameters": report.parameters, "rendered": report.rendered}
    )


@router.get(
    "/{report_id}/download",
    summary="Download a report",
    description="Returns the rendered artefact with the correct content type and filename.",
    response_class=Response,
)
async def download_report(
    report_id: uuid.UUID,
    reports: ReportServiceDep,
    _: Annotated[Any, Depends(require(Permission.REPORT_READ))],
    inline: bool = Query(False, description="Render in the browser instead of downloading."),
) -> Response:
    report = await reports.get(report_id)
    content = await reports.content(report)
    report_format = ReportFormat(report.format)
    extension = FILE_EXTENSIONS[report_format]
    disposition = "inline" if inline else "attachment"
    # The title is user-supplied. Interpolating it raw let a quote character
    # break out of the quoted filename and inject further header parameters.
    stem = "".join(
        ch if ch.isalnum() or ch in "._-" else "-" for ch in report.title.replace(" ", "-").lower()
    ).strip("-")[:60]
    filename = f"{stem or 'report'}.{extension}"

    return Response(
        content=content,
        media_type=CONTENT_TYPES[report_format],
        headers={"Content-Disposition": f'{disposition}; filename="{filename}"'},
    )


@router.get(
    "/{report_id}/report.html",
    summary="A report at a stable, linkable URL",
    description=(
        "The same self-contained HTML as `/download?inline=true`, at an address "
        "ending in `.html` so external documentation can link to a generated "
        "report and have it render.\n\n"
        "Only HTML reports are served here. Asking for a Markdown or JSON report "
        "as `.html` would return something whose content type contradicted its "
        "URL, so it is refused instead."
    ),
    response_class=Response,
    responses={409: {"description": "The report is not in HTML format."}},
)
async def report_html(
    report_id: uuid.UUID,
    reports: ReportServiceDep,
    _: Annotated[Any, Depends(require(Permission.REPORT_READ))],
) -> Response:
    report = await reports.get(report_id)
    if ReportFormat(report.format) is not ReportFormat.HTML:
        raise ConflictError(
            f"This report is in {report.format} format. Generate it as HTML to link it here.",
            code="not_html",
        )
    return Response(
        content=await reports.content(report),
        media_type=CONTENT_TYPES[ReportFormat.HTML],
        # No filename: this is a page to be read at its URL, not a download.
        headers={"Content-Disposition": "inline"},
    )


@router.delete("/{report_id}", response_model=MessageResponse, summary="Delete a report")
async def delete_report(
    report_id: uuid.UUID,
    reports: ReportServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.REPORT_DELETE))],
) -> MessageResponse:
    report = await reports.get(report_id)
    await reports.delete(report, actor=user, request=request_ctx)
    return MessageResponse(message="Report deleted")
