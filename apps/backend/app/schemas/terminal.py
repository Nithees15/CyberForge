# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Interactive terminal schemas."""

from __future__ import annotations

from datetime import datetime

from pydantic import Field

from app.schemas.common import SchemaBase, StrictSchemaBase


class TerminalCreateRequest(StrictSchemaBase):
    container_id: str = Field(min_length=1, max_length=120)
    rows: int = Field(default=24, ge=4, le=300)
    cols: int = Field(default=80, ge=20, le=500)
    #: One of the shells the server is willing to start, or null to detect one.
    #: Deliberately not free-form argv — the socket performs no permission
    #: check, so accepting arbitrary commands there would be unauthenticated
    #: exec (ADR-0057).
    shell: str | None = Field(default=None, max_length=64)
    #: Captures keystrokes, which includes passwords typed at an `su`, `ssh` or
    #: `mysql` prompt. Requires the server-side setting as well (ADR-0058).
    record_input: bool = False


class TerminalResponse(SchemaBase):
    id: str
    status: str
    close_reason: str | None = None
    container_id: str
    container_name: str | None = None
    user_id: str | None = None
    command: list[str] = Field(default_factory=list)
    records_input: bool = False
    has_recording: bool = False
    bytes_in: int = 0
    bytes_out: int = 0
    rows: int = 24
    cols: int = 80
    started_at: datetime | None = None
    closed_at: datetime | None = None
    duration_ms: int | None = None
    created_at: datetime


class TerminalTicketResponse(TerminalResponse):
    """Returned once, at mint. The ticket is never retrievable again."""

    ticket: str
    expires_in_seconds: int
    websocket_path: str
