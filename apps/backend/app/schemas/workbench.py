# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Exposure and payload-workbench schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import Field

from app.schemas.common import SchemaBase, StrictSchemaBase


class ExposureCreate(StrictSchemaBase):
    service_name: str = Field(min_length=1, max_length=120)
    container_port: int = Field(ge=1, le=65535)
    #: Required. An exposure with no stated reason is one nobody can review.
    reason: str = Field(min_length=3, max_length=500)
    ttl_minutes: int = Field(default=60, ge=1, le=1440)


class ExposureResponse(SchemaBase):
    id: str
    lab_id: str
    service_name: str
    host_port: int
    container_port: int
    url: str
    status: str
    reason: str
    expires_at: datetime
    created_at: datetime
    #: True on create until the lab restarts — a published port is fixed at
    #: container-create time, so the exposure is not live until then.
    restart_required: bool = False


class WorkbenchRequest(StrictSchemaBase):
    service_name: str = Field(min_length=1, max_length=120)
    method: str = Field(default="GET", max_length=10)
    port: int = Field(default=80, ge=1, le=65535)
    path: str = Field(default="/", max_length=2000)
    headers: dict[str, str] = Field(default_factory=dict, max_length=50)
    body: str | None = Field(default=None, max_length=100_000)


class WorkbenchResponse(SchemaBase):
    request: dict[str, Any]
    status_code: int
    reachable: bool
    headers: dict[str, str]
    body: str
    body_bytes: int
    truncated: bool
    stderr: str


class SavedRequestCreate(WorkbenchRequest):
    name: str = Field(min_length=1, max_length=200)
    lab_id: str | None = None


class SavedRequestResponse(SchemaBase):
    id: str
    name: str
    lab_id: str | None = None
    service_name: str
    method: str
    port: int
    path: str
    headers: dict[str, str]
    body: str | None = None
    created_at: datetime


class PayloadResponse(SchemaBase):
    id: str
    category: str
    name: str
    payload: str
    description: str | None = None
    is_builtin: bool
