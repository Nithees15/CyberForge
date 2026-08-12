# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""The event bus and the SSE stream.

The property this whole feature rests on is that **an event carries no data**.
Everything else — ordering, overflow, heartbeats — is mechanics. If a payload
ever appears on this channel it becomes a second authorisation surface, and the
first mistake in it is a data leak rather than a stale page.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints.events import _events
from app.models.enums import AuditAction
from app.models.user import User
from app.services import events as events_module
from app.services.audit_service import EventRecorder
from app.services.events import QUEUE_SIZE, Event, EventBus, Subscription

#: Per-test rather than module-wide: several checks below are pure data, and a
#: blanket mark makes pytest-asyncio warn on every one of them.
#:
#: Named `async_test` rather than the suite's usual `asyncio`, because this
#: module also uses the stdlib `asyncio` and the alias would shadow it.
async_test = pytest.mark.asyncio


async def _drain(subscription: Subscription, count: int) -> list[Event]:
    collected: list[Event] = []
    for _ in range(count):
        collected.append(await asyncio.wait_for(subscription.next_event(), timeout=1))
    return collected


# ------------------------------------------------------------------- the bus


@async_test
async def test_a_subscriber_receives_published_events() -> None:
    bus = EventBus()
    async with bus.subscribe() as sub:
        bus.publish(Event(type="lab.started", resource_type="lab", resource_id="l1"))

        (event,) = await _drain(sub, 1)

    assert event.type == "lab.started"
    assert event.resource_id == "l1"


@async_test
async def test_every_subscriber_receives_the_same_event() -> None:
    bus = EventBus()
    async with bus.subscribe() as first, bus.subscribe() as second:
        bus.publish(Event(type="lab.started"))

        assert (await _drain(first, 1))[0].type == "lab.started"
        assert (await _drain(second, 1))[0].type == "lab.started"


@async_test
async def test_publishing_with_no_subscribers_is_a_no_op() -> None:
    """The bus is called from inside every lifecycle operation. It must be
    free, and above all must not raise, when nobody is listening."""
    bus = EventBus()

    bus.publish(Event(type="lab.started"))

    assert bus.subscriber_count == 0


@async_test
async def test_a_subscriber_is_removed_when_its_context_exits() -> None:
    bus = EventBus()
    async with bus.subscribe():
        assert bus.subscriber_count == 1

    assert bus.subscriber_count == 0


@async_test
async def test_events_carry_a_monotonic_sequence() -> None:
    """So a client can notice it missed something and refetch wholesale."""
    bus = EventBus()
    async with bus.subscribe() as sub:
        bus.publish(Event(type="a"))
        bus.publish(Event(type="b"))

        first, second = await _drain(sub, 2)

    assert second.sequence == first.sequence + 1


# --------------------------------------------------------------- the payload


def test_an_event_carries_no_content() -> None:
    """The load-bearing property. Only ids and a type — never a resource.

    A payload here would make this a second authorisation surface, one with
    none of the checks the REST endpoints have.
    """
    event = Event(
        type="lab.updated", resource_type="lab", resource_id="l1", owner_id="u1", lab_id="l1"
    )

    assert set(event.to_dict()) <= {
        "type",
        "resource_type",
        "resource_id",
        "owner_id",
        "lab_id",
        "sequence",
    }


def test_absent_fields_are_omitted_rather_than_sent_as_null() -> None:
    assert "lab_id" not in Event(type="user.created").to_dict()


# --------------------------------------------------------------- overflow


@async_test
async def test_a_slow_subscriber_never_blocks_the_publisher() -> None:
    """A reader that has stalled must not be able to stall a lab start."""
    bus = EventBus()
    async with bus.subscribe():
        for index in range(QUEUE_SIZE * 2):
            bus.publish(Event(type=f"e{index}"))

    # Reaching here at all is the assertion: `publish` never awaited.
    assert bus.subscriber_count == 0


@async_test
async def test_an_overflowed_subscriber_gets_one_resync_not_a_flood() -> None:
    """The client's response to `resync` is to refetch everything, which makes
    the specific missed events irrelevant."""
    bus = EventBus()
    async with bus.subscribe() as sub:
        for index in range(QUEUE_SIZE + 10):
            bus.publish(Event(type=f"e{index}"))

        first, second = await _drain(sub, 2)

    assert first.type == "resync"
    assert second.type != "resync"


# ----------------------------------------------------- the emit integration


@async_test
async def test_an_audited_action_publishes_an_event(
    session: AsyncSession, admin_user: User
) -> None:
    """One call inside `emit` makes the whole platform an event source."""
    from app.services.events import get_event_bus

    bus = get_event_bus()
    async with bus.subscribe() as sub:
        await EventRecorder(session).emit(
            action=AuditAction.LAB_STARTED,
            verb="started",
            summary="admin started lab 'x'",
            actor=admin_user,
            resource_type="lab",
            resource_id="00000000-0000-0000-0000-000000000001",
        )

        (event,) = await _drain(sub, 1)

    assert event.type == "lab.started"
    assert event.resource_type == "lab"
    assert event.owner_id == str(admin_user.id)


@pytest.mark.parametrize("resource_id", [object(), 42, [1, 2], None])
def test_publish_accepts_anything_without_raising(resource_id: Any) -> None:
    """`publish` is called from inside every lifecycle operation.

    Observing an operation must never be able to break it, so an id of an
    unexpected type is dropped rather than raised. Parametrised over the shapes
    a caller might plausibly pass by mistake.
    """
    bus = EventBus()
    original = events_module._bus
    events_module._bus = bus
    try:
        events_module.publish("lab.started", resource_id=resource_id)
    finally:
        events_module._bus = original


# --------------------------------------------------------------- the endpoint


@async_test
async def test_the_stream_requires_authentication(client: AsyncClient) -> None:
    response = await client.get("/api/v1/events/stream")

    assert response.status_code == 401


@async_test
async def test_stats_reports_the_cross_process_limitation(auth_client: AsyncClient) -> None:
    """Stated in the API rather than left to be discovered: with a separate
    worker process, its events do not reach these subscribers."""
    response = await auth_client.get("/api/v1/events/stats")

    assert response.status_code == 200
    assert response.json()["cross_process"] is False


class _StubRequest:
    """Enough of `Request` for the frame generator.

    The generator is driven directly rather than through the test client: an
    SSE response never ends, and `is_disconnected()` does not fire under
    httpx's ASGI transport, so consuming it over HTTP simply hangs.
    """

    def __init__(self, *, disconnect_after: int = 1) -> None:
        self._remaining = disconnect_after

    async def is_disconnected(self) -> bool:
        self._remaining -= 1
        return self._remaining < 0


async def _frames(
    bus: EventBus, *, disconnect_after: int = 1, max_seconds: float = 5.0
) -> list[str]:
    request = _StubRequest(disconnect_after=disconnect_after)
    return [
        frame
        async for frame in _events(request, bus, "u1", max_seconds=max_seconds)  # type: ignore[arg-type]
    ]


@async_test
async def test_the_stream_opens_with_a_connected_frame() -> None:
    """So a client can tell "connected" from "connecting" without waiting for
    the first real event, which on a quiet system may be minutes away."""
    frames = await _frames(EventBus(), disconnect_after=0)

    assert frames[0].startswith("data: ")
    assert json.loads(frames[0][6:])["type"] == "connected"


@async_test
async def test_a_published_event_becomes_one_frame() -> None:
    bus = EventBus()
    request = _StubRequest(disconnect_after=2)
    generator = _events(request, bus, "u1", max_seconds=5.0)  # type: ignore[arg-type]

    assert "connected" in await generator.__anext__()
    bus.publish(Event(type="lab.started", resource_type="lab", resource_id="l1"))
    frame = await asyncio.wait_for(generator.__anext__(), timeout=2)
    await generator.aclose()

    payload = json.loads(frame.removeprefix("data: ").strip())
    assert payload["type"] == "lab.started"
    assert payload["resource_id"] == "l1"


@async_test
async def test_a_frame_is_a_single_line_of_json() -> None:
    """A literal newline inside `data:` starts a new SSE field, silently
    truncating the frame at that point."""
    bus = EventBus()
    request = _StubRequest(disconnect_after=2)
    generator = _events(request, bus, "u1", max_seconds=5.0)  # type: ignore[arg-type]

    await generator.__anext__()
    bus.publish(Event(type="lab.started", resource_id="a\nb"))
    frame = await asyncio.wait_for(generator.__anext__(), timeout=2)
    await generator.aclose()

    assert frame.count("data:") == 1
    assert "\n" not in frame.removeprefix("data: ").rstrip("\n")


@async_test
async def test_the_stream_ends_at_its_lifetime_cap() -> None:
    """`is_disconnected()` is not guaranteed to arrive — behind a proxy, or on
    a server that does not surface it, an unbounded stream leaks a subscription
    per abandoned tab."""
    bus = EventBus()

    frames = await _frames(bus, disconnect_after=1000, max_seconds=0.0)

    assert json.loads(frames[-1].removeprefix("data: ").strip())["type"] == "reconnect"
    assert bus.subscriber_count == 0


@async_test
async def test_the_subscription_is_released_when_the_client_goes(auth_client: AsyncClient) -> None:
    """A leaked subscription would keep receiving events forever."""
    from app.services.events import get_event_bus

    bus = get_event_bus()
    before = bus.subscriber_count

    await _frames(bus, disconnect_after=0)

    assert bus.subscriber_count == before


@async_test
async def test_the_response_disables_proxy_buffering(admin_user: User) -> None:
    """nginx buffers proxied responses by default, which would hold every frame
    until the buffer filled — turning a live stream into a late batch."""
    from app.api.v1.endpoints.events import stream_events

    # The response object is inspectable without consuming the body, which is
    # the only way to assert headers on an endless stream.
    response = await stream_events(_StubRequest(), admin_user)  # type: ignore[arg-type]

    assert response.media_type == "text/event-stream"
    assert response.headers["x-accel-buffering"] == "no"
    assert response.headers["cache-control"].startswith("no-cache")
