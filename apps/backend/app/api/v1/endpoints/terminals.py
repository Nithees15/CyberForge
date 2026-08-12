# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Interactive terminal: HTTP mint, WebSocket attach, recorded replay.

**No middleware runs for a `websocket` scope.** Not the rate limiter, not CSRF,
not `RequestContextMiddleware`, not `UnitOfWorkMiddleware`, and not the
`require(Permission...)` dependency chain. Everything those would have done is
either moved to the HTTP mint or re-implemented here explicitly — and each one
is commented where it happens, because the reason it is written out longhand is
not obvious from the code (ADR-0057).

Two traps worth naming up front, both of which produce a symptom that looks like
something else entirely:

* `SecurityHeadersMiddleware` sets `connect-src 'self'`, and browsers disagree
  about whether that covers `ws:`. A CSP-blocked WebSocket fails with **no
  network entry at all**, so it reads as the server never being contacted;
* nginx will not proxy a WebSocket without explicit `Upgrade`/`Connection`
  headers, and without them the handshake returns a plain 200 that the client
  reports as a protocol error.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, WebSocket, WebSocketDisconnect, status
from fastapi.responses import Response

from app.api.deps import (
    DbSession,
    Pagination,
    RequestCtx,
    SettingsDep,
    require,
)
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.logging import bind_request_context, get_logger
from app.core.permissions import Permission
from app.db.session import session_scope
from app.schemas.terminal import (
    TerminalCreateRequest,
    TerminalResponse,
    TerminalTicketResponse,
)
from app.services.docker import get_docker
from app.services.terminal_service import AsciicastRecorder, TerminalService

logger = get_logger(__name__)

router = APIRouter(prefix="/terminals", tags=["Terminals"])

#: Close codes. 4000+ is the application range, so the UI can explain *why* a
#: session ended rather than showing a generic disconnect.
CLOSE_IDLE = 4001
CLOSE_MAX_DURATION = 4002
CLOSE_UNAUTHORISED = 4003
CLOSE_UNAVAILABLE = 4004

#: Cap on a stored recording. A `yes` loop produces megabytes a second.
MAX_RECORDING_BYTES = 4 * 1024 * 1024


def _dict(row: Any) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "status": row.status,
        "close_reason": row.close_reason,
        "container_id": row.container_id,
        "container_name": row.container_name,
        "user_id": str(row.user_id) if row.user_id else None,
        "command": row.command,
        "records_input": row.records_input,
        "has_recording": row.recording_key is not None,
        "bytes_in": row.bytes_in,
        "bytes_out": row.bytes_out,
        "rows": row.rows,
        "cols": row.cols,
        "started_at": row.started_at,
        "closed_at": row.closed_at,
        "duration_ms": row.duration_ms,
        "created_at": row.created_at,
    }


# ------------------------------------------------------------------ HTTP mint


@router.post(
    "",
    response_model=TerminalTicketResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Mint a single-use terminal ticket",
    description=(
        "Authorises an interactive shell and returns a **one-time** ticket to "
        "open the WebSocket with.\n\n"
        "This is where every check happens. No middleware runs for a WebSocket "
        "scope, so the permission, the feature gates, the per-user session cap "
        "and the container's state are all verified here and the decision — "
        "including the exact argv permitted — is recorded on the session row "
        "(ADR-0057).\n\n"
        "The ticket is returned once, is valid for seconds, and is stored only "
        "as a hash. Redeeming it is a single atomic update, so it cannot be "
        "used twice."
    ),
    responses={409: {"description": "Terminals are disabled, or the limit is reached."}},
)
async def create_terminal(
    payload: TerminalCreateRequest,
    session: DbSession,
    request_ctx: RequestCtx,
    settings: SettingsDep,
    user: Annotated[Any, Depends(require(Permission.CONTAINER_EXEC))],
) -> TerminalTicketResponse:
    service = TerminalService(session, get_docker(), settings)
    row, ticket = await service.mint(
        container_id=payload.container_id,
        actor=user,
        rows=payload.rows,
        cols=payload.cols,
        shell=payload.shell,
        record_input=payload.record_input,
        request=request_ctx,
    )
    return TerminalTicketResponse.model_validate(
        {
            **_dict(row),
            "ticket": ticket,
            "expires_in_seconds": settings.terminal_ticket_ttl_seconds,
            "websocket_path": f"/api/v1/terminals/{row.id}/attach",
        }
    )


@router.get("", response_model=list[TerminalResponse], summary="List terminal sessions")
async def list_terminals(
    session: DbSession,
    params: Pagination,
    user: Annotated[Any, Depends(require(Permission.CONTAINER_EXEC))],
    mine_only: bool = Query(True, description="Only this user's sessions."),
) -> list[TerminalResponse]:
    rows = await TerminalService(session).list_recent(
        limit=params.page_size, user_id=user.id if mine_only else None
    )
    return [TerminalResponse.model_validate(_dict(row)) for row in rows]


@router.get(
    "/{session_id}/recording",
    summary="Download a session recording",
    description=(
        "asciicast v2. Output only unless the session was explicitly recorded "
        "with input, which the `records_input` field reports (ADR-0058)."
    ),
    response_class=Response,
)
async def get_recording(
    session_id: uuid.UUID,
    session: DbSession,
    _: Annotated[Any, Depends(require(Permission.CONTAINER_EXEC))],
) -> Response:
    from app.core.errors import NotFoundError  # noqa: PLC0415
    from app.services.storage.service import StorageService  # noqa: PLC0415

    row = await TerminalService(session).get(session_id)
    if not row.recording_key:
        raise NotFoundError("Recording", session_id)

    storage = StorageService(session)
    stored = await storage.repo.get_by_key(row.recording_key)
    if stored is None:
        raise NotFoundError("Recording", session_id)

    return Response(
        content=await storage.read(stored),
        media_type="application/x-asciicast",
        headers={"Content-Disposition": f'attachment; filename="terminal-{session_id}.cast"'},
    )


# ------------------------------------------------------------- the WebSocket


@router.websocket("/{session_id}/attach")
async def attach_terminal(websocket: WebSocket, session_id: uuid.UUID, ticket: str = "") -> None:
    """Attach to a pty.

    Reads its authorisation entirely from the ticket. The ticket arrives in the
    **first message**, not the query string: `RequestContextMiddleware` logs the
    path, so a query parameter would put a credential into our own logs, into
    nginx's, and into any `Referer` header (ADR-0057).
    """
    settings = get_settings()
    await websocket.accept()

    # Middleware would have done this. It does not run here, so a log line from
    # inside this handler would otherwise have no request context at all.
    bind_request_context(request_id=f"ws-{session_id}")

    # The ticket, from the first frame. A short deadline: a client that
    # connects and says nothing is not a client.
    try:
        opening = await asyncio.wait_for(websocket.receive_json(), timeout=5)
        presented = str(opening.get("ticket") or ticket or "")
    except (TimeoutError, WebSocketDisconnect, ValueError):
        await websocket.close(code=CLOSE_UNAUTHORISED, reason="no ticket presented")
        return

    # Its own short transaction. `UnitOfWorkMiddleware` returns early for
    # non-HTTP scopes, so nothing here commits automatically — and a session
    # held open for the socket's lifetime would pin one of five pool
    # connections for up to four hours.
    try:
        async with session_scope() as scope:
            service = TerminalService(scope, get_docker(), settings)
            row = await service.redeem(presented)
            if row.id != session_id:
                # The ticket is valid but for a different session. Same generic
                # message as any other failure.
                raise AppError("That terminal ticket is not valid.")
            command = list(row.command)
            container_id = row.container_id
            rows, cols = row.rows, row.cols
            record_input = row.records_input
    except Exception as exc:  # noqa: BLE001 — every failure closes the same way
        logger.info("terminal_attach_refused", session_id=str(session_id), error=str(exc))
        await websocket.close(code=CLOSE_UNAUTHORISED, reason="ticket rejected")
        return

    docker = get_docker()
    try:
        pty = await docker.exec_start_interactive(container_id, command, rows=rows, cols=cols)
    except Exception as exc:  # noqa: BLE001
        logger.warning("terminal_pty_failed", session_id=str(session_id), error=str(exc))
        async with session_scope() as scope:
            await TerminalService(scope).close(session_id, reason=f"could not open a pty: {exc}")
        await websocket.close(code=CLOSE_UNAVAILABLE, reason="could not open a shell")
        return

    recorder = (
        AsciicastRecorder(
            rows=rows, cols=cols, record_input=record_input, max_bytes=MAX_RECORDING_BYTES
        )
        if settings.terminal_recording_enabled
        else None
    )

    await _pump(
        websocket,
        pty,
        session_id,
        recorder=recorder,
        idle_timeout=settings.terminal_idle_timeout_seconds,
        max_duration=settings.terminal_max_duration_seconds,
    )


async def _pump(
    websocket: WebSocket,
    pty: Any,
    session_id: uuid.UUID,
    *,
    recorder: AsciicastRecorder | None,
    idle_timeout: float,
    max_duration: float,
) -> None:
    """Shuttle bytes both ways until something ends it.

    Two watchdogs, both necessary and neither sufficient alone: idle catches
    the forgotten tab, and max-duration catches `yes > /dev/null`, which is
    never idle. Each closes with a distinct code so the UI can explain itself
    rather than showing a bare disconnect.
    """
    started = time.monotonic()
    last_activity = started
    bytes_in = 0
    bytes_out = 0
    reason = "client closed the session"
    code = status.WS_1000_NORMAL_CLOSURE

    async def from_pty() -> None:
        nonlocal bytes_out, last_activity
        while True:
            chunk = await pty.read(timeout=1.0)
            if chunk:
                last_activity = time.monotonic()
                bytes_out += len(chunk)
                if recorder:
                    recorder.output(time.monotonic() - started, chunk)
                await websocket.send_bytes(chunk)

    async def from_client() -> None:
        nonlocal bytes_in, last_activity
        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                return
            last_activity = time.monotonic()

            if (data := message.get("bytes")) is not None:
                bytes_in += len(data)
                if recorder:
                    recorder.input(time.monotonic() - started, data)
                await pty.write(data)
                continue

            # Text frames are control messages, never keystrokes. Keeping the
            # two on separate frame types means a resize can never be typed
            # into the shell by accident.
            if (text := message.get("text")) is not None:
                await _control(pty, text)

    async def watchdog() -> None:
        nonlocal reason, code
        while True:
            await asyncio.sleep(1)
            now = time.monotonic()
            if now - last_activity > idle_timeout:
                reason, code = f"idle for more than {int(idle_timeout)}s", CLOSE_IDLE
                return
            if now - started > max_duration:
                reason, code = (
                    f"reached the {int(max_duration)}s session limit",
                    CLOSE_MAX_DURATION,
                )
                return

    tasks = [asyncio.create_task(coro()) for coro in (from_pty, from_client, watchdog)]
    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        for task in done:
            if (error := task.exception()) and not isinstance(error, WebSocketDisconnect):
                reason = f"terminal error: {error}"
                logger.warning("terminal_pump_failed", session_id=str(session_id), error=str(error))
    finally:
        for task in tasks:
            task.cancel()
        with contextlib.suppress(Exception):
            await pty.close()

        # A fresh transaction, because the one that redeemed the ticket was
        # closed before the socket started.
        async with session_scope() as scope:
            await TerminalService(scope).close(
                session_id,
                reason=reason,
                bytes_in=bytes_in,
                bytes_out=bytes_out,
                recording=recorder.render() if recorder and not recorder.is_empty else None,
            )

        with contextlib.suppress(Exception):
            await websocket.close(code=code, reason=reason[:120])


async def _control(pty: Any, text: str) -> None:
    """Handle a control frame. Only resize is understood."""
    import json  # noqa: PLC0415

    try:
        message = json.loads(text)
    except ValueError:
        return
    if message.get("type") != "resize":
        return
    # Clamped: a client-supplied geometry reaches an ioctl, and absurd values
    # make the pty misbehave in ways that look like a rendering bug.
    rows = max(4, min(int(message.get("rows", 24)), 300))
    cols = max(20, min(int(message.get("cols", 80)), 500))
    await pty.resize(rows=rows, cols=cols)
