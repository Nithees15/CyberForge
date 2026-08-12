# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Prometheus HTTP instrumentation middleware.

Kept separate from ``app.core.middleware`` so the metrics module never has to
import the middleware module (and vice versa), avoiding a cycle.
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp

from app.core import metrics

RequestHandler = Callable[[Request], Awaitable[Response]]


class PrometheusMiddleware(BaseHTTPMiddleware):
    """Record request counts and latency, labelled by *route template*.

    Labelling by the matched route (``/api/v1/labs/{lab_id}``) rather than the
    raw path keeps metric cardinality bounded regardless of how many labs exist.
    """

    def __init__(self, app: ASGIApp, *, metrics_path: str = "/metrics") -> None:
        super().__init__(app)
        self._metrics_path = metrics_path

    async def dispatch(self, request: Request, call_next: RequestHandler) -> Response:
        if request.url.path == self._metrics_path:
            return await call_next(request)

        metrics.http_requests_in_flight.inc()
        started = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            return response
        finally:
            duration = time.perf_counter() - started
            metrics.http_requests_in_flight.dec()
            metrics.observe_request(
                method=request.method,
                path=metrics.normalize_path(request),
                status=status_code,
                duration_seconds=duration,
            )
