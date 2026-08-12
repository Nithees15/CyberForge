# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""HTTP middleware stack.

Order matters. Registered outermost-first in ``app.main``:

    RequestContextMiddleware   assigns a request id, binds log context, times it
    SecurityHeadersMiddleware  adds hardening headers to every response
    BodySizeLimitMiddleware    rejects oversized uploads before they are buffered
    CSRFMiddleware             double-submit validation for cookie auth
    RateLimitMiddleware        coarse per-identity throttling
    CORSMiddleware             (from starlette, added last => runs first)
    UnitOfWorkMiddleware       innermost: commits before the response is sent
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Final

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import Settings, get_settings
from app.core.errors import PROBLEM_CONTENT_TYPE, CSRFError, PayloadTooLargeError, RateLimitedError
from app.core.logging import bind_request_context, clear_request_context, get_logger
from app.core.rate_limit import RateLimiter, get_rate_limiter
from app.core.security import compare_digest

logger = get_logger(__name__)

RequestHandler = Callable[[Request], Awaitable[Response]]

REQUEST_ID_HEADER: Final = "X-Request-ID"
SAFE_METHODS: Final[frozenset[str]] = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})

#: Paths that must never be throttled or CSRF-checked (liveness probes, metrics).
_INFRA_PATHS: Final[frozenset[str]] = frozenset(
    {"/health", "/health/live", "/health/ready", "/metrics", "/favicon.ico"}
)


def _problem_response(
    *,
    status: int,
    code: str,
    title: str,
    detail: str,
    instance: str,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={
            "type": f"https://cyberforge.local/problems/{code.replace('_', '-')}",
            "title": title,
            "status": status,
            "detail": detail,
            "instance": instance,
            "code": code,
        },
        media_type=PROBLEM_CONTENT_TYPE,
        headers=headers,
    )


class UnitOfWorkMiddleware:
    """Commit the request's transaction before the response reaches the client.

    ``get_db`` yields the session and commits in its exit code. FastAPI runs that
    exit code outside the endpoint call, and every middleware above is a
    ``BaseHTTPMiddleware`` — which turns the inner response into a stream pumped
    between tasks. The response could therefore be fully delivered while the
    commit was still pending, so a client that created a resource and
    immediately used it got ``404``: the API had acknowledged a write nobody
    could yet read. Against the local stack that failed ~60% of the time, and it
    also meant a crash in the gap discarded an acknowledged write.

    Committing on ``http.response.start`` closes both: the status line does not
    leave until the transaction is durable. Errors are left alone — the
    dependency rolls those back, and services that must persist before raising
    (ADR-0030) commit explicitly.

    Pure ASGI rather than ``BaseHTTPMiddleware``: it must wrap ``send`` itself,
    which the base class does not expose.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start" and message["status"] < 400:
                session = scope.get("state", {}).get("db")
                if session is not None and session.in_transaction():
                    await session.commit()
            await send(message)

        await self.app(scope, receive, send_wrapper)


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Assign a request id, bind logging context, and emit an access log line.

    The request id is echoed in ``X-Request-ID`` so a user-visible error can be
    correlated with a server log line.
    """

    def __init__(self, app: ASGIApp, *, settings: Settings | None = None) -> None:
        super().__init__(app)
        self._settings = settings or get_settings()

    async def dispatch(self, request: Request, call_next: RequestHandler) -> Response:
        request_id = request.headers.get(REQUEST_ID_HEADER) or uuid.uuid4().hex
        request.state.request_id = request_id

        clear_request_context()
        bind_request_context(
            request_id=request_id,
            method=request.method,
            path=request.url.path,
            client=request.client.host if request.client else None,
        )

        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            duration_ms = (time.perf_counter() - started) * 1000
            logger.exception("request_failed", duration_ms=round(duration_ms, 2))
            clear_request_context()
            raise

        duration_ms = (time.perf_counter() - started) * 1000
        response.headers[REQUEST_ID_HEADER] = request_id
        response.headers["Server-Timing"] = f"app;dur={duration_ms:.1f}"

        if request.url.path not in _INFRA_PATHS:
            log = logger.warning if response.status_code >= 500 else logger.info
            log(
                "request_completed",
                status_code=response.status_code,
                duration_ms=round(duration_ms, 2),
            )
        clear_request_context()
        return response


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Apply defence-in-depth response headers.

    The CSP is deliberately strict. It permits ``'unsafe-inline'`` for styles
    only, because the bundled Grafana-style dashboards and the report renderer
    inline their CSS; scripts have no such allowance.
    """

    def __init__(self, app: ASGIApp, *, settings: Settings | None = None) -> None:
        super().__init__(app)
        self._settings = settings or get_settings()
        self._csp = "; ".join(
            [
                "default-src 'self'",
                "script-src 'self'",
                "style-src 'self' 'unsafe-inline'",
                "img-src 'self' data: blob:",
                "font-src 'self' data:",
                # `ws:`/`wss:` are listed explicitly. Browsers disagree about
                # whether `'self'` covers a WebSocket to the same origin, and a
                # CSP-blocked handshake fails with **no network entry at all** —
                # which reads as the server never being contacted (ADR-0057).
                "connect-src 'self' ws: wss:",
                "frame-ancestors 'none'",
                "base-uri 'self'",
                "form-action 'self'",
                "object-src 'none'",
            ]
        )

    async def dispatch(self, request: Request, call_next: RequestHandler) -> Response:
        response = await call_next(request)
        headers = response.headers
        headers.setdefault("X-Content-Type-Options", "nosniff")
        headers.setdefault("X-Frame-Options", "DENY")
        headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        headers.setdefault(
            "Permissions-Policy", "geolocation=(), microphone=(), camera=(), payment=()"
        )
        headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        headers.setdefault("X-Permitted-Cross-Domain-Policies", "none")

        # Swagger UI / ReDoc load their assets from a CDN; exempt just those paths.
        if request.url.path not in {"/docs", "/redoc", "/docs/oauth2-redirect"}:
            headers.setdefault("Content-Security-Policy", self._csp)

        if self._settings.is_production:
            headers.setdefault("Strict-Transport-Security", "max-age=63072000; includeSubDomains")
        return response


class BodySizeLimitMiddleware(BaseHTTPMiddleware):
    """Reject oversized request bodies using the declared Content-Length.

    Chunked uploads without a Content-Length are enforced by the streaming
    upload handler in ``app.services.storage`` instead.
    """

    def __init__(self, app: ASGIApp, *, max_bytes: int) -> None:
        super().__init__(app)
        self._max_bytes = max_bytes

    async def dispatch(self, request: Request, call_next: RequestHandler) -> Response:
        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                declared = int(content_length)
            except ValueError:
                declared = 0
            if declared > self._max_bytes:
                error = PayloadTooLargeError(
                    f"Request body of {declared} bytes exceeds the {self._max_bytes} byte limit"
                )
                return _problem_response(
                    status=error.status_code,
                    code=error.code,
                    title=error.title,
                    detail=error.detail,
                    instance=request.url.path,
                )
        return await call_next(request)


class CSRFMiddleware(BaseHTTPMiddleware):
    """Double-submit-cookie CSRF protection (ADR-0006).

    Only requests that authenticate *via cookie* are checked. A request carrying
    an ``Authorization: Bearer`` header cannot be forged cross-site (the browser
    will not attach it automatically), so it is exempt — this keeps CLI and
    scripted API clients simple without weakening browser protection.
    """

    def __init__(self, app: ASGIApp, *, settings: Settings | None = None) -> None:
        super().__init__(app)
        self._settings = settings or get_settings()

    async def dispatch(self, request: Request, call_next: RequestHandler) -> Response:
        if not self._settings.csrf_enabled or request.method in SAFE_METHODS:
            return await call_next(request)
        if request.url.path in _INFRA_PATHS:
            return await call_next(request)

        # Bearer-authenticated requests are not CSRF-exploitable.
        if request.headers.get("authorization", "").lower().startswith("bearer "):
            return await call_next(request)

        # No session cookie at all => nothing to forge (e.g. first login).
        refresh_cookie = request.cookies.get(self._settings.refresh_cookie_name)
        if refresh_cookie is None:
            return await call_next(request)

        cookie_token = request.cookies.get(self._settings.csrf_cookie_name)
        header_token = request.headers.get(self._settings.csrf_header_name)
        if not cookie_token or not header_token or not compare_digest(cookie_token, header_token):
            error = CSRFError()
            logger.warning("csrf_rejected", path=request.url.path, method=request.method)
            return _problem_response(
                status=error.status_code,
                code=error.code,
                title=error.title,
                detail=error.detail,
                instance=request.url.path,
            )
        return await call_next(request)


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Coarse per-identity throttling applied to the whole API surface.

    Endpoint-specific tiers (login, for instance) are applied additionally by an
    explicit dependency, so a brute-force attempt burns both budgets.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        limiter: RateLimiter | None = None,
        settings: Settings | None = None,
    ) -> None:
        super().__init__(app)
        self._limiter = limiter or get_rate_limiter()
        self._settings = settings or get_settings()

    def _identity(self, request: Request) -> str:
        user_id = getattr(request.state, "user_id", None)
        if user_id:
            return f"user:{user_id}"
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            return f"ip:{forwarded.split(',')[0].strip()}"
        return f"ip:{request.client.host if request.client else 'unknown'}"

    async def dispatch(self, request: Request, call_next: RequestHandler) -> Response:
        if not self._limiter.enabled or request.url.path in _INFRA_PATHS:
            return await call_next(request)

        tier = "default" if request.method in SAFE_METHODS else "mutation"
        try:
            result = await self._limiter.enforce(self._identity(request), tier=tier)
        except RateLimitedError as error:
            return _problem_response(
                status=error.status_code,
                code=error.code,
                title=error.title,
                detail=error.detail,
                instance=request.url.path,
                headers=error.headers,
            )

        response = await call_next(request)
        for key, value in result.headers().items():
            response.headers.setdefault(key, value)
        return response
