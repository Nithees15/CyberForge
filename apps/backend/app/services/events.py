# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""In-process event bus for live UI updates.

Every page in the product polls. That is correct and cheap when nothing is
happening, and wrong the moment something is: a lab takes ten seconds to start
and the user watches a stale status for up to the poll interval.

**The load-bearing decision: an event carries an invalidation hint, never
data.** A published event says *what changed*, not *what it changed to*:

    {"type": "lab.updated", "resource_type": "lab", "resource_id": "...",
     "owner_id": "...", "lab_id": "..."}

The client invalidates the matching query key and refetches through the REST
endpoint it was already authorised to call. Nothing that a subscriber was not
already entitled to read can leak, because nothing is sent (ADR-0055). The
alternative — pushing the changed object — would make this stream a second,
parallel authorisation surface, and the first mistake in it would be a data
leak rather than a stale page.

Subscription is per-connection with a bounded queue. On overflow the subscriber
gets a single ``resync`` rather than blocking the publisher: a slow reader must
never be able to stall a lab lifecycle operation.

Cross-process fan-out is **not** implemented. With ``jobs_run_in_api=false`` the
worker is a separate process and its events do not reach API subscribers, so a
lab that auto-sleeps in the background updates on the fallback poll instead of
instantly. That is a real limitation, stated here rather than discovered later;
Redis pub/sub is the seam if it ever matters.
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections.abc import AsyncIterator
from dataclasses import asdict, dataclass
from typing import Any

from app.core.logging import get_logger

logger = get_logger(__name__)

#: Per-subscriber buffer. Deep enough to absorb a burst — starting a ten-service
#: lab emits a dozen events in a second — shallow enough that a reader who has
#: gone away is noticed rather than accumulating megabytes.
QUEUE_SIZE = 100


@dataclass(slots=True)
class Event:
    """A hint that something changed. Deliberately carries no payload.

    ``owner_id`` and ``lab_id`` exist for *filtering*, not for authorisation:
    they let a subscriber ignore events for resources it does not display. They
    are ids the subscriber can already obtain from the REST API, so including
    them reveals nothing new.
    """

    type: str
    resource_type: str | None = None
    resource_id: str | None = None
    owner_id: str | None = None
    lab_id: str | None = None
    #: Monotonic per-process counter. Lets a client notice it missed something,
    #: which is the cue to refetch everything rather than trust its cache.
    sequence: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v is not None}


class Subscription:
    """One subscriber's view of the bus.

    Owns both the queue and the overflow flag, so reading and the "did I miss
    anything" check cannot get out of step.

    A plain class rather than a dataclass: subscriptions live in a `set` and
    need identity semantics, but `@dataclass` generates `__eq__` and therefore
    sets `__hash__ = None`. Two subscriptions with empty queues are still two
    different connections, so value equality would be wrong even if it worked.
    """

    __slots__ = ("_overflowed", "queue")

    def __init__(self) -> None:
        self.queue: asyncio.Queue[Event] = asyncio.Queue(maxsize=QUEUE_SIZE)
        self._overflowed = False

    def _offer(self, event: Event) -> None:
        try:
            self.queue.put_nowait(event)
        except asyncio.QueueFull:
            # Mark and move on. Dropping the connection would punish a client
            # for a momentary stall; blocking would punish the publisher for
            # the client's.
            self._overflowed = True

    async def next_event(self) -> Event:
        """Await the next event, collapsing an overflow into a single `resync`.

        A plain coroutine rather than an async generator. Nesting a generator
        inside the endpoint's own generator let `StopAsyncIteration` escape at
        teardown, which PEP 479 turns into
        `RuntimeError: async generator raised StopAsyncIteration` — a confusing
        error at disconnect time for what is simply "the client went away".
        """
        while True:
            event = await self.queue.get()
            if self._overflowed:
                self._overflowed = False
                # One "you missed things" rather than a burst of them. The
                # client's response is to refetch everything, which makes the
                # specific missed events irrelevant.
                return Event(type="resync", sequence=event.sequence)
            return event


class EventBus:
    """Fan-out to every current subscriber. In-process only."""

    def __init__(self) -> None:
        self._subscribers: set[Subscription] = set()
        self._sequence = 0

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)

    def publish(self, event: Event) -> None:
        """Deliver to every subscriber. Never blocks, never raises.

        Synchronous and non-awaiting on purpose. It is called from inside
        `EventRecorder.emit`, which every lifecycle operation already passes
        through — a publish that could block or fail there would make the event
        system able to break the operation it is only meant to observe.
        """
        if not self._subscribers:
            return

        self._sequence += 1
        event.sequence = self._sequence

        for subscriber in list(self._subscribers):
            subscriber._offer(event)

    @contextlib.asynccontextmanager
    async def subscribe(self) -> AsyncIterator[Subscription]:
        """Register a subscriber for the life of the context."""
        subscription = Subscription()
        self._subscribers.add(subscription)
        logger.debug("event_subscriber_added", total=len(self._subscribers))
        try:
            yield subscription
        finally:
            self._subscribers.discard(subscription)
            logger.debug("event_subscriber_removed", total=len(self._subscribers))


_bus = EventBus()


def get_event_bus() -> EventBus:
    return _bus


def publish(
    event_type: str,
    *,
    resource_type: str | None = None,
    resource_id: Any = None,
    owner_id: Any = None,
    lab_id: Any = None,
) -> None:
    """Convenience wrapper. Ids are stringified so callers can pass UUIDs."""
    _bus.publish(
        Event(
            type=event_type,
            resource_type=resource_type,
            resource_id=_as_str(resource_id),
            owner_id=_as_str(owner_id),
            lab_id=_as_str(lab_id),
        )
    )


def _as_str(value: Any) -> str | None:
    if value is None:
        return None
    return str(value) if isinstance(value, uuid.UUID | str) else None
