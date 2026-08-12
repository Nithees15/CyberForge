# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Server-sent events: live invalidation hints for the UI.

An ordinary HTTP GET, so the whole middleware stack applies and authentication
is the same `CurrentUser` dependency every other endpoint uses. No second auth
path, no ticket, no token in a query string.

**The stream carries no data.** Each event says what changed; the client
invalidates the matching query key and refetches through the REST endpoint it
was already authorised to call (ADR-0055). That is what makes an unfiltered
broadcast safe: a subscriber learns that *a* lab changed, not what it says.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from app.api.deps import CurrentUser
from app.core.logging import get_logger
from app.services.events import Event, EventBus, get_event_bus

logger = get_logger(__name__)

router = APIRouter(prefix="/events", tags=["Events"])

#: Sent when nothing has happened, to keep the connection from being reaped.
#: A proxy will close an idle upstream, and the browser then reconnects — which
#: works, but produces a reconnect storm on a quiet system. 20s is comfortably
#: under nginx's 60s default `proxy_read_timeout`.
HEARTBEAT_SECONDS = 20.0

#: A stream is closed after this long and the client reconnects.
#:
#: Not a timeout — a deliberate bound. `is_disconnected()` is the only signal
#: that a client has gone, and it is not guaranteed to arrive: a dropped
#: connection behind a proxy, or an ASGI server that does not surface the
#: disconnect, leaves a generator and its subscription alive forever. Capping
#: the lifetime means the worst case is one wasted hour per abandoned tab
#: rather than an unbounded leak. Reconnecting costs an SSE client one request.
MAX_STREAM_SECONDS = 3600.0


def _sse(data: dict[str, Any], *, event: str | None = None) -> str:
    """Format one SSE frame.

    `json.dumps` with no newlines matters: a literal newline inside `data:`
    starts a new field and silently truncates the frame.
    """
    lines = []
    if event:
        lines.append(f"event: {event}")
    lines.append(f"data: {json.dumps(data, separators=(',', ':'))}")
    return "\n".join(lines) + "\n\n"


async def _events(
    request: Request,
    bus: EventBus,
    user_id: str,
    *,
    max_seconds: float = MAX_STREAM_SECONDS,
) -> AsyncIterator[str]:
    """Yield frames until the client goes away or the lifetime cap is reached."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max_seconds

    async with bus.subscribe() as subscription:
        # An opening frame so the client can distinguish "connected" from
        # "connecting" without waiting for the first real event, which on a
        # quiet system may be minutes away.
        yield _sse({"type": "connected", "heartbeat_seconds": HEARTBEAT_SECONDS})

        while loop.time() < deadline:
            if await request.is_disconnected():
                break
            try:
                event = await asyncio.wait_for(subscription.next_event(), timeout=HEARTBEAT_SECONDS)
            except TimeoutError:
                # A comment frame, not an event: the client's parser ignores it
                # and no query is invalidated by a heartbeat.
                yield ": keep-alive\n\n"
                continue

            yield _sse(_visible(event, user_id))

        # Named, so a reconnect after this is not mistaken for an error.
        yield _sse({"type": "reconnect", "reason": "stream lifetime reached"})


def _visible(event: Event, user_id: str) -> dict[str, Any]:
    """The dict actually sent.

    Nothing is filtered out by recipient. There is nothing worth filtering:
    the event carries ids the subscriber can already read from the REST API and
    no content whatsoever. Filtering here would create the *impression* of an
    authorisation boundary in a place that must not be relied on as one — the
    real boundary is the REST endpoint the client refetches through.
    """
    return event.to_dict()


@router.get(
    "/stream",
    summary="Live change notifications",
    description=(
        "A `text/event-stream` of **invalidation hints**. Each event names a "
        "resource that changed; it never carries the resource itself.\n\n"
        "The client invalidates the matching cache key and refetches through "
        "the ordinary REST endpoint, which is where authorisation actually "
        "happens — so this stream cannot leak anything (ADR-0055).\n\n"
        "A `resync` event means the server dropped events for a slow reader: "
        "refetch everything rather than trusting the cache.\n\n"
        "Events originate in the API process only. With a separate worker "
        "process, background changes such as auto-sleep arrive on the client's "
        "fallback poll rather than instantly."
    ),
    response_class=StreamingResponse,
)
async def stream_events(request: Request, user: CurrentUser) -> StreamingResponse:
    bus = get_event_bus()
    return StreamingResponse(
        _events(request, bus, str(user.id)),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            # nginx buffers proxied responses by default, which holds every
            # frame until the buffer fills — turning a live stream into a
            # batch delivery minutes late. This header disables it per
            # response, so the stream works even if the proxy config is not
            # updated.
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/stats", summary="Event bus statistics")
async def event_stats(user: CurrentUser) -> dict[str, Any]:
    """How many streams are open. Useful for confirming the feature is live."""
    bus = get_event_bus()
    return {
        "subscribers": bus.subscriber_count,
        "heartbeat_seconds": HEARTBEAT_SECONDS,
        "max_stream_seconds": MAX_STREAM_SECONDS,
        # Stated rather than implied: with a separate worker process, its
        # events do not reach these subscribers.
        "cross_process": False,
    }
