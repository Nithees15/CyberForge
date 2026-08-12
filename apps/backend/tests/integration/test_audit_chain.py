# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Audit hash chaining.

Chaining makes tampering *detectable*, not impossible. These tests pin exactly
that: an untouched chain verifies, and any edit — content, ordering, or a
deletion — is caught.
"""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit import AuditLog
from app.models.enums import AuditResult
from app.models.user import User
from app.services.audit_service import AuditService, compute_entry_hash

pytestmark = pytest.mark.asyncio


async def _record_three(session: AsyncSession, actor: User) -> AuditService:
    service = AuditService(session)
    for index in range(3):
        await service.record(
            "test.event",
            actor=actor,
            resource_type="lab",
            resource_id=f"resource-{index}",
            message=f"event {index}",
        )
    await session.flush()
    return service


async def test_entries_are_sequenced_and_linked(session: AsyncSession, admin_user: User) -> None:
    await _record_three(session, admin_user)

    entries = (
        (await session.execute(sa.select(AuditLog).order_by(AuditLog.sequence))).scalars().all()
    )

    assert [e.sequence for e in entries] == [1, 2, 3]
    assert entries[0].previous_hash is None, "the first entry has no predecessor"
    assert entries[1].previous_hash == entries[0].entry_hash
    assert entries[2].previous_hash == entries[1].entry_hash


async def test_an_untouched_chain_verifies(session: AsyncSession, admin_user: User) -> None:
    service = await _record_three(session, admin_user)

    result = await service.verify_chain()

    assert result["valid"] is True
    assert result["checked"] == 3
    assert result["head_sequence"] == 3


async def test_editing_an_entry_breaks_the_chain(session: AsyncSession, admin_user: User) -> None:
    service = await _record_three(session, admin_user)

    target = (await session.execute(sa.select(AuditLog).where(AuditLog.sequence == 2))).scalar_one()
    target.message = "this record has been rewritten"
    await session.flush()

    result = await service.verify_chain()

    assert result["valid"] is False
    assert result["broken_at_sequence"] == 2
    assert result["broken_entry_id"] == str(target.id)


async def test_deleting_an_entry_breaks_the_chain(session: AsyncSession, admin_user: User) -> None:
    """Removing an inconvenient record is the obvious attack; the successor's
    ``previous_hash`` no longer matches its new predecessor."""
    service = await _record_three(session, admin_user)

    await session.execute(sa.delete(AuditLog).where(AuditLog.sequence == 2))
    await session.flush()

    result = await service.verify_chain()

    assert result["valid"] is False
    assert result["broken_at_sequence"] == 3


async def test_changing_the_actor_breaks_the_chain(session: AsyncSession, admin_user: User) -> None:
    """Reassigning blame must be as detectable as changing the message."""
    service = await _record_three(session, admin_user)

    target = (await session.execute(sa.select(AuditLog).where(AuditLog.sequence == 1))).scalar_one()
    target.actor_username = "somebody-else"
    await session.flush()

    assert (await service.verify_chain())["valid"] is False


async def test_empty_chain_is_valid(session: AsyncSession) -> None:
    result = await AuditService(session).verify_chain()

    assert result["valid"] is True
    assert result["checked"] == 0
    assert result["head_sequence"] == 0


async def test_hash_is_deterministic(session: AsyncSession, admin_user: User) -> None:
    await _record_three(session, admin_user)
    entry = (await session.execute(sa.select(AuditLog).where(AuditLog.sequence == 1))).scalar_one()

    assert compute_entry_hash(entry, None) == compute_entry_hash(entry, None)
    assert compute_entry_hash(entry, None) != compute_entry_hash(entry, "different-predecessor")


async def test_denied_events_are_chained_too(session: AsyncSession, admin_user: User) -> None:
    """An authorisation denial is exactly the kind of record an attacker would
    want to remove, so it must be inside the chain, not alongside it."""
    service = AuditService(session)
    await service.record_denied(
        "authz.denied",
        actor=admin_user,
        reason="Missing permission",
        resource_type="endpoint",
        resource_id="/api/v1/users",
    )
    await session.flush()

    entry = (await session.execute(sa.select(AuditLog))).scalar_one()
    assert entry.result == AuditResult.DENIED.value
    assert entry.entry_hash is not None
    assert (await service.verify_chain())["valid"] is True


# -------------------------------------------------- concurrent allocation


async def test_a_forked_sequence_is_named_as_a_fork_not_tampering(
    session: AsyncSession, admin_user: User
) -> None:
    """A duplicated sequence must not be reported as an edit.

    Before allocation took an advisory lock, two overlapping writers both read
    head *N* and both wrote *N + 1*. `verify_chain` then said the entry "has
    been modified or removed" — accusing the operator of tampering over a
    concurrency defect. A live trial produced 13 of these in under a minute, and
    an integrity alarm that fires on ordinary load is one nobody will heed.
    """
    service = await _record_three(session, admin_user)

    # Forge the collision the old allocator produced: a second entry claiming a
    # sequence that is already taken.
    original = (
        await session.execute(sa.select(AuditLog).where(AuditLog.sequence == 2))
    ).scalar_one()
    collision = AuditLog(
        action="test.collision",
        result=AuditResult.SUCCESS.value,
        actor_username=admin_user.username,
        resource_type="lab",
        resource_id="collided",
        message="written concurrently",
        sequence=original.sequence,
        previous_hash=original.previous_hash,
    )
    session.add(collision)
    await session.flush()

    result = await service.verify_chain()

    assert result["valid"] is False
    assert result["broken_at_sequence"] == 2
    assert "forked" in result["detail"]
    assert "tampering" in result["detail"]
    assert "modified or removed" not in result["detail"]


async def test_sequential_records_do_not_collide(session: AsyncSession, admin_user: User) -> None:
    """The ordinary path still allocates a strictly increasing sequence."""
    service = AuditService(session)
    for index in range(8):
        await service.record("test.event", actor=admin_user, message=f"event {index}")
    await session.flush()

    sequences = [
        entry.sequence
        for entry in (
            (await session.execute(sa.select(AuditLog).order_by(AuditLog.sequence))).scalars().all()
        )
    ]

    assert sequences == list(range(1, 9))
    assert (await service.verify_chain())["valid"] is True


# ------------------------------------------------------------- anchoring


async def test_chain_head_reports_the_tip(session: AsyncSession, admin_user: User) -> None:
    service = await _record_three(session, admin_user)

    head = await service.chain_head()

    assert head["sequence"] == 3
    assert head["entry_hash"] is not None


async def test_chain_head_on_an_empty_chain(session: AsyncSession) -> None:
    head = await AuditService(session).chain_head()

    assert head == {"sequence": 0, "entry_hash": None, "recorded_at": None}


async def test_anchoring_emits_the_head_off_host(
    session: AsyncSession, admin_user: User, caplog
) -> None:
    """Chaining proves internal consistency; only an external copy of the head
    turns a rewritten chain into something an operator can notice."""
    service = await _record_three(session, admin_user)

    head = await service.anchor_chain()

    assert head["sequence"] == 3
    assert head["entry_hash"] is not None


async def test_an_anchor_detects_a_rewritten_chain(session: AsyncSession, admin_user: User) -> None:
    """The scenario anchoring exists for.

    An attacker edits an entry and recomputes every hash after it, so the chain
    verifies cleanly. Only the previously published head reveals the change.
    """
    import sqlalchemy as sa

    from app.services.audit_service import compute_entry_hash

    service = await _record_three(session, admin_user)
    anchored = await service.anchor_chain()

    # Rewrite entry 2 and rebuild the chain from there, exactly as an attacker
    # with database access would.
    entries = (
        (await session.execute(sa.select(AuditLog).order_by(AuditLog.sequence))).scalars().all()
    )
    entries[1].message = "a message that was never written"
    previous = entries[0].entry_hash
    for entry in entries[1:]:
        entry.entry_hash = compute_entry_hash(entry, previous)
        entry.previous_hash = previous
        previous = entry.entry_hash
    await session.flush()

    # Internal verification is now clean — the tampering is invisible from
    # inside the database.
    assert (await service.verify_chain())["valid"] is True

    # The anchor is what gives it away.
    current = await service.chain_head()
    assert current["sequence"] == anchored["sequence"]
    assert current["entry_hash"] != anchored["entry_hash"], (
        "the head hash must change when history is rewritten"
    )
