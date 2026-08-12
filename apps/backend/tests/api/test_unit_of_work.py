# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""The request must not be acknowledged before its transaction is durable.

``get_db`` commits in the exit code of a ``yield`` dependency, which FastAPI runs
outside the endpoint call. Every middleware above it is a ``BaseHTTPMiddleware``,
so Starlette pumps the response between tasks and it could be fully delivered
while the commit was still pending. A client that created a resource and
immediately used it then got ``404`` — the API had acknowledged a write nobody
could read yet. Against a live stack that failed roughly 60% of the time.

``UnitOfWorkMiddleware`` commits on ``http.response.start``. These tests pin the
ordering directly rather than trying to race it, because a timing test that
passes on a fast machine proves nothing.
"""

from __future__ import annotations

import pytest
from httpx import AsyncClient
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

from app.core.middleware import UnitOfWorkMiddleware

pytestmark = pytest.mark.asyncio


class _RecordingSession:
    """Stands in for the session, recording when it was committed."""

    def __init__(self, events: list[str]) -> None:
        self._events = events
        self._open = True

    def in_transaction(self) -> bool:
        return self._open

    async def commit(self) -> None:
        self._open = False
        self._events.append("commit")


#: A minimal HTTP scope; the middleware only reads `type` and `state`.
SCOPE: dict = {
    "type": "http",
    "asgi": {"version": "3.0"},
    "http_version": "1.1",
    "method": "POST",
    "path": "/thing",
    "raw_path": b"/thing",
    "query_string": b"",
    "root_path": "",
    "scheme": "http",
    "headers": [],
    "client": ("test", 1),
    "server": ("test", 80),
}


async def _receive() -> dict:
    return {"type": "http.request", "body": b"", "more_body": False}


async def test_commit_precedes_the_response_start() -> None:
    """The ordering that matters: nothing is sent until the write is durable."""
    events: list[str] = []

    async def endpoint(request):
        request.scope.setdefault("state", {})["db"] = _RecordingSession(events)
        return JSONResponse({"ok": True}, status_code=201)

    inner = Starlette(routes=[Route("/thing", endpoint, methods=["POST"])])
    app = UnitOfWorkMiddleware(inner)

    async def send(message: dict) -> None:
        events.append(message["type"])

    await app(dict(SCOPE), _receive, send)

    assert "commit" in events, "the transaction was never committed"
    assert events.index("commit") < events.index("http.response.start"), (
        "the response started before the commit — a client could read its own write and miss it"
    )


async def test_a_failed_response_is_not_committed() -> None:
    """A 4xx must be rolled back by the dependency, not silently persisted."""
    events: list[str] = []

    async def endpoint(request):
        request.scope.setdefault("state", {})["db"] = _RecordingSession(events)
        return JSONResponse({"detail": "nope"}, status_code=409)

    app = UnitOfWorkMiddleware(Starlette(routes=[Route("/thing", endpoint, methods=["POST"])]))

    async def send(message: dict) -> None:
        events.append(message["type"])

    await app(dict(SCOPE), _receive, send)

    assert "commit" not in events


async def test_non_http_scopes_pass_through() -> None:
    """Websocket and lifespan traffic must not be touched."""
    seen: list[str] = []

    async def inner(scope, receive, send) -> None:
        seen.append(scope["type"])

    await UnitOfWorkMiddleware(inner)({"type": "lifespan"}, None, None)  # type: ignore[arg-type]

    assert seen == ["lifespan"]


async def test_a_created_resource_is_readable_immediately(auth_client: AsyncClient) -> None:
    """End to end through the real app: create, then read on the next request."""
    created = await auth_client.post("/api/v1/labs", json={"name": "Read your own write"})
    assert created.status_code == 201
    lab_id = created.json()["id"]

    fetched = await auth_client.get(f"/api/v1/labs/{lab_id}")
    assert fetched.status_code == 200, "the API acknowledged a write it could not then read"
