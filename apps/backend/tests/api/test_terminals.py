# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Interactive terminals: ticket minting, redemption, recording.

The WebSocket handler runs under **no middleware** — no rate limiter, no CSRF,
no permission dependency. Everything those would have enforced happens at mint
time and is recorded on the session row, so almost everything worth pinning here
is about that row being the real authorisation boundary (ADR-0057).
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import ConflictError, PermissionDeniedError
from app.core.security import hash_opaque_token
from app.models.terminal import TerminalSession
from app.models.user import User
from app.services.terminal_service import (
    SHELL_CANDIDATES,
    AsciicastRecorder,
    TerminalService,
)

async_test = pytest.mark.asyncio


@pytest.fixture
def terminals_on(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "docker_exec_enabled", True, raising=False)
    monkeypatch.setattr(settings, "terminal_enabled", True, raising=False)


async def _running_container(fake_docker: Any) -> str:
    from app.services.docker.adapter import ContainerSpec

    info = await fake_docker.create_container(
        ContainerSpec(name="term-target", image="alpine:3.20")
    )
    await fake_docker.start_container(info.id)
    return info.id


# ------------------------------------------------------------------- the gates


@async_test
async def test_terminals_are_disabled_by_default(
    session: AsyncSession, admin_user: User, fake_docker: Any
) -> None:
    container = await _running_container(fake_docker)

    with pytest.raises(ConflictError):
        await TerminalService(session, fake_docker).mint(container_id=container, actor=admin_user)


@async_test
async def test_a_terminal_needs_exec_enabled_too(
    session: AsyncSession, admin_user: User, fake_docker: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A terminal is exec with persistence. An operator who disabled exec did
    not mean "except the good version"."""
    monkeypatch.setattr(get_settings(), "terminal_enabled", True, raising=False)
    monkeypatch.setattr(get_settings(), "docker_exec_enabled", False, raising=False)
    container = await _running_container(fake_docker)

    with pytest.raises(ConflictError) as caught:
        await TerminalService(session, fake_docker).mint(container_id=container, actor=admin_user)

    assert caught.value.code == "exec_disabled"


@async_test
async def test_a_stopped_container_cannot_have_a_terminal(
    session: AsyncSession, admin_user: User, fake_docker: Any, terminals_on: None
) -> None:
    from app.services.docker.adapter import ContainerSpec

    info = await fake_docker.create_container(ContainerSpec(name="cold", image="alpine:3.20"))

    with pytest.raises(ConflictError) as caught:
        await TerminalService(session, fake_docker).mint(container_id=info.id, actor=admin_user)

    assert "running" in str(caught.value)


@async_test
async def test_the_session_cap_is_enforced(
    session: AsyncSession,
    admin_user: User,
    fake_docker: Any,
    terminals_on: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The only limit on the socket path — no rate limiter runs there."""
    monkeypatch.setattr(get_settings(), "terminal_max_sessions_per_user", 2, raising=False)
    container = await _running_container(fake_docker)
    service = TerminalService(session, fake_docker)

    await service.mint(container_id=container, actor=admin_user)
    await service.mint(container_id=container, actor=admin_user)

    with pytest.raises(ConflictError) as caught:
        await service.mint(container_id=container, actor=admin_user)
    assert caught.value.code == "too_many_sessions"


# ------------------------------------------------------------------ the ticket


@async_test
async def test_the_ticket_is_returned_once_and_stored_only_as_a_hash(
    session: AsyncSession, admin_user: User, fake_docker: Any, terminals_on: None
) -> None:
    """A stored ticket is a stored credential."""
    container = await _running_container(fake_docker)

    row, ticket = await TerminalService(session, fake_docker).mint(
        container_id=container, actor=admin_user
    )

    assert ticket
    assert row.ticket_hash == hash_opaque_token(ticket)
    assert ticket not in json.dumps(row.context)


@async_test
async def test_a_ticket_can_be_redeemed_exactly_once(
    session: AsyncSession, admin_user: User, fake_docker: Any, terminals_on: None
) -> None:
    """Redemption is one conditional UPDATE, so a leaked ticket cannot be
    replayed even by a simultaneous second attempt."""
    container = await _running_container(fake_docker)
    service = TerminalService(session, fake_docker)
    _, ticket = await service.mint(container_id=container, actor=admin_user)

    redeemed = await service.redeem(ticket)
    assert redeemed.status == "active"

    with pytest.raises(PermissionDeniedError):
        await service.redeem(ticket)


@async_test
async def test_an_expired_ticket_is_refused(
    session: AsyncSession,
    admin_user: User,
    fake_docker: Any,
    terminals_on: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "terminal_ticket_ttl_seconds", -1, raising=False)
    container = await _running_container(fake_docker)
    service = TerminalService(session, fake_docker)
    _, ticket = await service.mint(container_id=container, actor=admin_user)

    with pytest.raises(PermissionDeniedError):
        await service.redeem(ticket)


@async_test
async def test_an_unknown_ticket_is_refused(session: AsyncSession, fake_docker: Any) -> None:
    with pytest.raises(PermissionDeniedError):
        await TerminalService(session, fake_docker).redeem("not-a-real-ticket")


@async_test
async def test_every_ticket_failure_gives_the_same_message(
    session: AsyncSession, admin_user: User, fake_docker: Any, terminals_on: None
) -> None:
    """Distinguishing "expired" from "unknown" tells an attacker which tickets
    exist."""
    container = await _running_container(fake_docker)
    service = TerminalService(session, fake_docker)
    _, ticket = await service.mint(container_id=container, actor=admin_user)
    await service.redeem(ticket)

    with pytest.raises(PermissionDeniedError) as used:
        await service.redeem(ticket)
    with pytest.raises(PermissionDeniedError) as unknown:
        await service.redeem("nope")

    assert str(used.value) == str(unknown.value)


@async_test
async def test_an_unredeemed_ticket_is_expired_so_it_stops_counting(
    session: AsyncSession,
    admin_user: User,
    fake_docker: Any,
    terminals_on: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A minted-but-unused ticket counts against the cap; without expiry a few
    abandoned clicks lock a user out of opening any terminal."""
    monkeypatch.setattr(get_settings(), "terminal_ticket_ttl_seconds", -1, raising=False)
    container = await _running_container(fake_docker)
    service = TerminalService(session, fake_docker)
    await service.mint(container_id=container, actor=admin_user)

    assert await service.expire_stale() == 1
    row = (await session.execute(__import__("sqlalchemy").select(TerminalSession))).scalar_one()
    assert row.status == "expired"


# ------------------------------------------------------------------ the argv


@async_test
async def test_the_permitted_command_is_recorded_on_the_row(
    session: AsyncSession, admin_user: User, fake_docker: Any, terminals_on: None
) -> None:
    """The socket runs this and nothing else — it never takes a command from
    the client, because there is no permission check there."""
    container = await _running_container(fake_docker)

    row, _ = await TerminalService(session, fake_docker).mint(
        container_id=container, actor=admin_user
    )

    assert row.command
    assert row.command[0] in {"/bin/sh", *SHELL_CANDIDATES}


@async_test
async def test_an_arbitrary_shell_is_refused(
    session: AsyncSession, admin_user: User, fake_docker: Any, terminals_on: None
) -> None:
    """Accepting free-form argv would be unauthenticated exec once it reached
    the socket."""
    container = await _running_container(fake_docker)

    with pytest.raises(PermissionDeniedError):
        await TerminalService(session, fake_docker).mint(
            container_id=container, actor=admin_user, shell="/bin/sh -c 'curl evil'"
        )


@async_test
@pytest.mark.parametrize("shell", SHELL_CANDIDATES)
async def test_a_known_shell_is_accepted(
    session: AsyncSession, admin_user: User, fake_docker: Any, terminals_on: None, shell: str
) -> None:
    container = await _running_container(fake_docker)

    row, _ = await TerminalService(session, fake_docker).mint(
        container_id=container, actor=admin_user, shell=shell
    )

    assert row.command == [shell]


# ----------------------------------------------------------------- the audit


@async_test
async def test_opening_a_terminal_is_audited_with_the_command(
    session: AsyncSession, admin_user: User, fake_docker: Any, terminals_on: None
) -> None:
    import sqlalchemy as sa

    from app.models.audit import AuditLog

    container = await _running_container(fake_docker)
    await TerminalService(session, fake_docker).mint(container_id=container, actor=admin_user)
    await session.flush()

    entry = (
        await session.execute(
            sa.select(AuditLog).where(AuditLog.action == "container.exec").limit(1)
        )
    ).scalar_one_or_none()

    assert entry is not None
    assert entry.actor_id == admin_user.id


# -------------------------------------------------------------- the recording


def test_a_recording_is_valid_asciicast_v2() -> None:
    """v2 is a JSON header line then one JSON array per event — the format
    `asciinema` and every web player already read."""
    recorder = AsciicastRecorder(rows=24, cols=80, record_input=False, max_bytes=10_000)
    recorder.output(0.5, b"hello\r\n")

    lines = recorder.render().decode().strip().split("\n")

    header = json.loads(lines[0])
    assert header["version"] == 2
    assert header["width"] == 80 and header["height"] == 24
    event = json.loads(lines[1])
    assert event[1] == "o" and event[2] == "hello\r\n"


def test_input_is_not_recorded_by_default() -> None:
    """A recording of input contains whatever was typed at an `su`, `ssh` or
    `mysql` prompt."""
    recorder = AsciicastRecorder(rows=24, cols=80, record_input=False, max_bytes=10_000)

    recorder.input(0.1, b"hunter2\n")

    assert recorder.is_empty
    assert b"hunter2" not in recorder.render()


def test_input_is_recorded_and_labelled_when_asked_for() -> None:
    """The header says so, so a reader of the file knows keystrokes are present
    without having to infer it."""
    recorder = AsciicastRecorder(rows=24, cols=80, record_input=True, max_bytes=10_000)

    recorder.input(0.1, b"ls\n")

    header = json.loads(recorder.render().decode().split("\n")[0])
    assert header["title"] == "input recorded"
    assert b'"i"' in recorder.render()


def test_a_runaway_recording_is_truncated_with_a_marker() -> None:
    """`yes` produces megabytes a second, and the recording is stored."""
    recorder = AsciicastRecorder(rows=24, cols=80, record_input=False, max_bytes=200)

    for index in range(500):
        recorder.output(index * 0.01, b"y" * 100)

    rendered = recorder.render()
    assert len(rendered) < 2000
    assert b"recording truncated" in rendered


def test_a_chunk_split_mid_codepoint_does_not_lose_the_session() -> None:
    """Output is a byte stream, so a chunk can end mid-character."""
    recorder = AsciicastRecorder(rows=24, cols=80, record_input=False, max_bytes=10_000)

    recorder.output(0.1, "é".encode()[:1])  # half of a two-byte character

    assert json.loads(recorder.render().decode().split("\n")[1])[1] == "o"


def test_an_empty_recording_is_not_worth_storing() -> None:
    assert AsciicastRecorder(rows=24, cols=80, record_input=False, max_bytes=100).is_empty
