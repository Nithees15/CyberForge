# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Interactive terminals: minting, redeeming, recording.

ADR-0023 said the in-browser console is one-shot on purpose, and that a subtly
wrong terminal is worse than none. That still holds — `ExecConsole` stays, and
is the more auditable path. This adds the other one, for when `vi`, `top` and
tab completion are the actual task.

**Authorisation happens at mint time, over ordinary HTTP.** This is the whole
design (ADR-0057). No middleware runs for a `websocket` scope: no rate limiter,
no CSRF, no request-context binding, no permission dependency. So `POST
/terminals` — an ordinary request with the full stack — performs every check and
records the decision on a row. The socket handler redeems a single-use ticket
and runs exactly the argv that row names. It never accepts a command from the
client, because there is nowhere left to check one.

Rejected alternatives, both worse:

* **token as a query parameter** — `RequestContextMiddleware` logs `path`, so an
  access token would land in our own logs, nginx's, and any `Referer`;
* **cookies** — undoes ADR-0006 and makes the endpoint CSRF-reachable, since
  browsers attach cookies to cross-origin WebSocket handshakes and there is no
  preflight to stop them.
"""

from __future__ import annotations

import json
import uuid
from datetime import timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError
from app.core.logging import get_logger
from app.core.security import generate_opaque_token, hash_opaque_token
from app.db.base import utcnow
from app.models.enums import AuditAction, StorageKind
from app.models.terminal import TerminalSession
from app.models.user import User
from app.services.audit_service import EventRecorder, RequestContext
from app.services.docker import DockerAdapter, get_docker

logger = get_logger(__name__)

#: The shell to try, in order. A container may have none of them — a distroless
#: image, or a scratch image with one static binary — and saying so is better
#: than opening a socket that immediately dies.
SHELL_CANDIDATES = ("/bin/bash", "/bin/sh", "/busybox/sh")

#: Marker written into a recording when input capture is on, so a reader of the
#: file knows keystrokes are present without having to infer it.
RECORDS_INPUT_TITLE = "input recorded"


class TerminalService:
    """Mints tickets, redeems them, and closes sessions."""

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

    # ------------------------------------------------------------------ mint
    async def mint(
        self,
        *,
        container_id: str,
        actor: User,
        rows: int = 24,
        cols: int = 80,
        shell: str | None = None,
        record_input: bool = False,
        request: RequestContext | None = None,
    ) -> tuple[TerminalSession, str]:
        """Authorise a terminal and return the session plus its one-time ticket.

        Every check that the socket cannot perform happens here.
        """
        self._require_enabled()

        info = await self.docker.get_container(container_id)
        if info is None:
            raise NotFoundError("Container", container_id)
        if info.state != "running":
            raise ConflictError(
                f"Container '{info.name}' is {info.state}. A terminal needs a running container.",
                code="invalid_state_transition",
            )

        await self._enforce_session_cap(actor)

        command = self._shell_command(shell)
        ticket = generate_opaque_token()

        session = TerminalSession(
            status="pending",
            user_id=actor.id,
            container_id=info.id,
            container_name=info.name,
            ticket_hash=hash_opaque_token(ticket),
            ticket_expires_at=utcnow()
            + timedelta(seconds=self.settings.terminal_ticket_ttl_seconds),
            command=command,
            records_input=record_input and self.settings.terminal_record_input,
            rows=rows,
            cols=cols,
            context={
                "ip_address": request.ip_address if request else None,
                "user_agent": request.user_agent if request else None,
                "request_id": request.request_id if request else None,
            },
        )
        self.session.add(session)
        await self.session.flush()

        await self.events.emit(
            action=AuditAction.CONTAINER_EXEC,
            verb="opened a terminal in",
            summary=(
                f"{actor.display_name} opened an interactive terminal in "
                f"'{info.name}' ({' '.join(command)})"
            ),
            actor=actor,
            resource_type="terminal_session",
            resource_id=session.id,
            resource_label=info.name,
            icon="terminal",
            # A shell is a shell. Recorded at the same severity as any other
            # remote-code path so it is visible in a filtered audit view.
            severity="warning",
            context={
                "container_id": info.id,
                "command": command,
                "records_input": session.records_input,
            },
            request=request,
        )

        # Returned once and never stored — a stored ticket is a stored
        # credential. Only its hash lives on the row.
        return session, ticket

    def _require_enabled(self) -> None:
        if not self.settings.docker_exec_enabled:
            raise ConflictError(
                "Container exec is disabled on this server, and a terminal is exec "
                "with persistence. Set CYBERFORGE_DOCKER_EXEC_ENABLED=1 first.",
                code="exec_disabled",
            )
        if not self.settings.terminal_enabled:
            raise ConflictError(
                "Interactive terminals are disabled on this server. Set "
                "CYBERFORGE_TERMINAL_ENABLED=1 to allow them.",
                code="terminal_disabled",
            )

    async def _enforce_session_cap(self, actor: User) -> None:
        """Bound a user's concurrent sessions.

        The only limit on the socket path: no rate limiter runs there, so
        without this one user can hold open as many ptys as they can click.
        """
        open_now = await self.session.scalar(
            sa.select(sa.func.count())
            .select_from(TerminalSession)
            .where(
                TerminalSession.user_id == actor.id,
                TerminalSession.status.in_(["pending", "active"]),
            )
        )
        if (open_now or 0) >= self.settings.terminal_max_sessions_per_user:
            raise ConflictError(
                f"You already have {open_now} terminal sessions open, which is the limit. "
                "Close one before opening another.",
                code="too_many_sessions",
            )

    def _shell_command(self, shell: str | None) -> list[str]:
        """The argv to run. Fixed at mint time and never taken from the socket.

        A caller may *choose* among known shells but cannot supply arbitrary
        argv: the socket has no permission check, so "run what the client asks"
        would be an unauthenticated exec.
        """
        if shell is None:
            # Try each in turn inside one `sh -c`, so a container with only
            # busybox still gets a working prompt.
            attempts = " || ".join(
                f"command -v {c} >/dev/null 2>&1 && exec {c}" for c in SHELL_CANDIDATES
            )
            return ["/bin/sh", "-c", f"{attempts} || echo 'no shell in this image' "]
        if shell not in SHELL_CANDIDATES:
            raise PermissionDeniedError(
                f"'{shell}' is not a shell this server will start. "
                f"Choose one of: {', '.join(SHELL_CANDIDATES)}."
            )
        return [shell]

    # ---------------------------------------------------------------- redeem
    async def redeem(self, ticket: str) -> TerminalSession:
        """Exchange a ticket for its session, exactly once.

        One conditional UPDATE, so two simultaneous redemptions cannot both
        succeed — a check-then-write would let a leaked ticket be used twice.
        """
        now = utcnow()
        result = await self.session.execute(
            sa.update(TerminalSession)
            .where(
                TerminalSession.ticket_hash == hash_opaque_token(ticket),
                TerminalSession.status == "pending",
                TerminalSession.redeemed_at.is_(None),
                TerminalSession.ticket_expires_at > now,
            )
            .values(status="active", redeemed_at=now, started_at=now)
            .returning(TerminalSession.id)
        )
        session_id = result.scalar_one_or_none()
        if session_id is None:
            # Deliberately one message for every failure mode — unknown,
            # expired, already used. Distinguishing them tells an attacker
            # which tickets exist.
            raise PermissionDeniedError("That terminal ticket is not valid.")

        loaded = await self.session.get(TerminalSession, session_id)
        if loaded is None:  # pragma: no cover — just updated it
            raise PermissionDeniedError("That terminal ticket is not valid.")
        return loaded

    # ----------------------------------------------------------------- close
    async def close(
        self,
        session_id: uuid.UUID,
        *,
        reason: str,
        bytes_in: int = 0,
        bytes_out: int = 0,
        recording: bytes | None = None,
    ) -> None:
        """Record the end of a session, and its recording if there is one."""
        row = await self.session.get(TerminalSession, session_id)
        if row is None:
            return

        row.status = "closed"
        row.close_reason = reason[:200]
        row.closed_at = utcnow()
        row.bytes_in = bytes_in
        row.bytes_out = bytes_out
        if row.started_at:
            row.duration_ms = int((row.closed_at - row.started_at).total_seconds() * 1000)

        if recording:
            from app.services.storage.service import StorageService  # noqa: PLC0415

            stored = await StorageService(self.session).store_bytes(
                recording,
                filename=f"terminal-{session_id}.cast",
                kind=StorageKind.ARCHIVE,
                content_type="application/x-asciicast",
                audit=False,  # the session close event below is the record
            )
            row.recording_key = stored.object_key

        await self.session.flush()
        logger.info(
            "terminal_session_closed",
            session_id=str(session_id),
            reason=reason,
            bytes_in=bytes_in,
            bytes_out=bytes_out,
        )

    async def expire_stale(self) -> int:
        """Close sessions whose ticket was never redeemed.

        A minted-but-unused ticket counts against the per-user cap, so without
        this a few abandoned clicks lock a user out of opening any terminal.
        """
        # `returning(id)` rather than `rowcount`: SQLAlchemy 2.0 types
        # `execute()` as `Result`, which has no `rowcount` — only `CursorResult`
        # does, and reaching for it would need a cast that lies about the type.
        result = await self.session.execute(
            sa.update(TerminalSession)
            .where(
                TerminalSession.status == "pending",
                TerminalSession.ticket_expires_at < utcnow(),
            )
            .values(status="expired", close_reason="ticket was never redeemed")
            .returning(TerminalSession.id)
        )
        return len(result.scalars().all())

    # ------------------------------------------------------------------ read
    async def get(self, session_id: uuid.UUID) -> TerminalSession:
        row = await self.session.get(TerminalSession, session_id)
        if row is None:
            raise NotFoundError("Terminal session", session_id)
        return row

    async def list_recent(self, *, limit: int = 50, user_id: uuid.UUID | None = None) -> Any:
        statement = sa.select(TerminalSession).order_by(TerminalSession.created_at.desc())
        if user_id is not None:
            statement = statement.where(TerminalSession.user_id == user_id)
        result = await self.session.execute(statement.limit(limit))
        return list(result.scalars().all())


class AsciicastRecorder:
    """Builds an asciicast v2 document as the session runs.

    v2 is a JSON header line followed by one JSON array per event, so it can be
    appended to without re-serialising, and it is the format `asciinema` and
    every web player already read. Writing our own would mean writing a player
    too (ADR-0058).

    **Output only unless input recording is explicitly enabled.** A recording of
    input contains whatever the user typed, which includes passwords entered at
    an `su`, `ssh` or `mysql` prompt.
    """

    def __init__(self, *, rows: int, cols: int, record_input: bool, max_bytes: int) -> None:
        self._record_input = record_input
        self._max_bytes = max_bytes
        self._size = 0
        self._truncated = False
        header = {
            "version": 2,
            "width": cols,
            "height": rows,
            # No `timestamp`: it would be the only wall-clock value in the file
            # and the session row already carries `started_at`.
            "env": {"TERM": "xterm-256color"},
        }
        if record_input:
            header["title"] = RECORDS_INPUT_TITLE
        self._lines = [json.dumps(header, separators=(",", ":"))]

    def output(self, at: float, data: bytes) -> None:
        self._append(at, "o", data)

    def input(self, at: float, data: bytes) -> None:
        if not self._record_input:
            return
        self._append(at, "i", data)

    def _append(self, at: float, kind: str, data: bytes) -> None:
        if self._size >= self._max_bytes:
            if not self._truncated:
                self._truncated = True
                self._lines.append(
                    json.dumps([at, "o", "\r\n[recording truncated]\r\n"], separators=(",", ":"))
                )
            return
        # `errors="replace"`: a chunk can end mid-codepoint because it is a
        # byte stream, and a decode error must not lose the whole session.
        text = data.decode("utf-8", errors="replace")
        line = json.dumps([round(at, 6), kind, text], separators=(",", ":"))
        self._size += len(line)
        self._lines.append(line)

    def render(self) -> bytes:
        return ("\n".join(self._lines) + "\n").encode("utf-8")

    @property
    def is_empty(self) -> bool:
        """True when only the header exists — nothing worth storing."""
        return len(self._lines) <= 1
