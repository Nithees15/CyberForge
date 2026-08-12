# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""FastAPI application factory.

Startup order is deliberate and failure-tolerant: only PostgreSQL is a hard
dependency. Redis, MinIO and Docker each degrade to a documented fallback so the
platform boots on a machine where only the database is running (ADR-0010).
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.v1.router import api_router
from app.core.cache import cache_manager
from app.core.config import Settings, get_settings
from app.core.errors import PROBLEM_CONTENT_TYPE, AppError
from app.core.instrumentation import PrometheusMiddleware
from app.core.logging import configure_logging, get_logger
from app.core.metrics import initialize_metrics, register_scrape_hook, render_metrics
from app.core.middleware import (
    BodySizeLimitMiddleware,
    CSRFMiddleware,
    RateLimitMiddleware,
    RequestContextMiddleware,
    SecurityHeadersMiddleware,
    UnitOfWorkMiddleware,
)
from app.core.tracing import configure_tracing, shutdown_tracing
from app.db.session import dispose_engine, session_scope
from app.services.docker import get_docker, initialize_docker, shutdown_docker
from app.services.resource_monitor import get_resource_monitor
from app.services.storage.service import initialize_storage, shutdown_storage

logger = get_logger(__name__)


# ---------------------------------------------------------------- lifespan


async def _startup(app: FastAPI, settings: Settings) -> None:
    configure_logging(settings)
    initialize_metrics()
    logger.info(
        "starting",
        project=settings.project_name,
        version=settings.version,
        environment=settings.env.value,
    )

    # -- cache (optional) ----------------------------------------------------
    await cache_manager.initialize()

    # -- docker (optional) ---------------------------------------------------
    docker = await initialize_docker(settings)
    monitor = get_resource_monitor()
    monitor.set_docker(docker)
    app.state.docker = docker

    # -- object storage (optional, with filesystem fallback) -----------------
    try:
        backend = await initialize_storage(settings)
        logger.info("storage_backend_selected", backend=backend.name)
    except Exception as exc:  # noqa: BLE001 — never block startup on storage
        logger.warning("storage_initialization_failed", error=str(exc))

    # -- database bootstrap + plugins ---------------------------------------
    try:
        from app.db.seed import bootstrap  # noqa: PLC0415

        async with session_scope() as session:
            await bootstrap(session, settings)
    except Exception as exc:  # noqa: BLE001
        # A missing/unmigrated database must produce a clear log line, not a
        # stack trace at first request. /health/ready will report unhealthy.
        logger.error(
            "bootstrap_failed",
            error=str(exc),
            hint="Have migrations been applied? Run: alembic upgrade head",
        )

    if settings.plugins_enabled and settings.plugins_autoload:
        try:
            from app.services.plugin_service import PluginService  # noqa: PLC0415

            async with session_scope() as session:
                loaded = await PluginService(session, settings=settings).autoload_enabled()
            if loaded:
                _mount_plugin_routes(app, settings)
        except Exception as exc:  # noqa: BLE001 — one bad plugin must not block boot
            logger.warning("plugin_autoload_failed", error=str(exc))

    # Refresh host gauges lazily, at scrape time, rather than on a timer.
    async def _scrape_hook() -> None:
        from app.core.metrics import apply_system_sample  # noqa: PLC0415

        apply_system_sample(await monitor.sample())

    register_scrape_hook(_scrape_hook)

    if settings.resource_history_enabled:
        app.state.history_task = asyncio.create_task(_resource_history_loop(settings))
        logger.info(
            "resource_history_enabled",
            interval_seconds=settings.resource_history_interval_seconds,
        )

    # -- background jobs (optional) -----------------------------------------
    # Importing the handlers module is what registers them, so it must happen
    # before the worker starts claiming work.
    if settings.jobs_enabled:
        try:
            from app.services import job_handlers  # noqa: PLC0415
            from app.services.jobs import get_worker  # noqa: PLC0415

            async with session_scope() as session:
                scheduled = await job_handlers.schedule_recurring(session)

            if settings.jobs_run_in_api:
                get_worker().start()
            logger.info(
                "jobs_ready",
                in_process_worker=settings.jobs_run_in_api,
                recurring_scheduled=scheduled,
            )
        except Exception as exc:  # noqa: BLE001 — deferred work must not block boot
            logger.warning("jobs_initialization_failed", error=str(exc))

    logger.info("startup_complete", docs="/docs" if settings.docs_enabled else "disabled")


async def _shutdown(app: FastAPI) -> None:
    logger.info("shutting_down")

    task: asyncio.Task[Any] | None = getattr(app.state, "history_task", None)
    if task is not None:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    # Stopped first: a worker mid-job needs the database and Docker to finish
    # cleanly, and both are torn down below.
    from app.services.jobs import get_worker  # noqa: PLC0415

    await get_worker().stop()

    shutdown_tracing()
    await shutdown_docker()
    await shutdown_storage()
    await cache_manager.close()
    await dispose_engine()
    logger.info("shutdown_complete")


async def _resource_history_loop(settings: Settings) -> None:
    """Opt-in background sampler.

    Disabled by default (ADR-0009). When enabled it also trims old rows, so the
    table cannot grow without bound.
    """
    from app.models.system import ResourceSample  # noqa: PLC0415
    from app.repositories.infrastructure import ResourceSampleRepository  # noqa: PLC0415
    from app.repositories.lab import LabRepository  # noqa: PLC0415

    monitor = get_resource_monitor()
    interval = max(settings.resource_history_interval_seconds, 10)

    while True:
        try:
            await asyncio.sleep(interval)
            sample = await monitor.sample(force=True)
            disks = sample.get("disks") or [{}]
            primary = disks[0] if disks else {}
            docker_info = sample.get("docker", {})

            async with session_scope() as session:
                running = await LabRepository(session).count(status="running")
                session.add(
                    ResourceSample(
                        cpu_percent=sample["cpu"]["percent"],
                        cpu_count=sample["cpu"]["count_logical"],
                        load_average_1m=(sample["cpu"].get("load_average") or [None])[0],
                        memory_total_bytes=sample["memory"]["total_bytes"],
                        memory_used_bytes=sample["memory"]["used_bytes"],
                        memory_percent=sample["memory"]["percent"],
                        swap_used_bytes=sample["memory"]["swap_used_bytes"],
                        disk_total_bytes=primary.get("total_bytes", 0),
                        disk_used_bytes=primary.get("used_bytes", 0),
                        disk_percent=primary.get("percent", 0.0),
                        process_rss_bytes=sample["process"]["rss_bytes"],
                        containers_running=docker_info.get("containers_running", 0),
                        containers_total=docker_info.get("containers_total", 0),
                        labs_running=running,
                        detail={"disks": sample.get("disks", [])},
                    )
                )
                await ResourceSampleRepository(session).purge_older_than(
                    hours=settings.resource_history_retention_hours
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — the loop must survive one bad sample
            logger.warning("resource_history_sample_failed", error=str(exc))


def _mount_plugin_routes(app: FastAPI, settings: Settings) -> None:
    """Mount routers contributed by loaded plugins.

    Every plugin router is namespaced under ``/api/v1/plugins/{slug}`` so a
    plugin can never shadow a core route (ADR-0013).
    """
    from app.plugins.loader import get_plugin_loader  # noqa: PLC0415

    loader = get_plugin_loader()
    for slug, plugin in loader.loaded.items():
        if plugin.router is None:
            continue
        prefix = f"{settings.api_v1_prefix}/plugins/{slug}{plugin.mount_path}"
        app.include_router(plugin.router, prefix=prefix, tags=[f"plugin:{slug}"])
        logger.info("plugin_routes_mounted", plugin=slug, prefix=prefix)


# ------------------------------------------------------- exception handlers


def _register_exception_handlers(app: FastAPI) -> None:
    """Guarantee every error leaves as RFC 9457 Problem Details (ADR-0021)."""

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        if exc.status_code >= 500:
            logger.error("app_error", code=exc.code, detail=exc.detail, path=request.url.path)
        return JSONResponse(
            status_code=exc.status_code,
            content=exc.to_problem(instance=request.url.path),
            media_type=PROBLEM_CONTENT_TYPE,
            headers=exc.headers or None,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        errors = [
            {
                "field": ".".join(str(part) for part in error["loc"][1:]) or str(error["loc"][0]),
                "message": error["msg"],
                "type": error["type"],
            }
            for error in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content={
                "type": "https://cyberforge.local/problems/validation-error",
                "title": "Request validation failed",
                "status": 422,
                "detail": f"{len(errors)} field(s) failed validation",
                "instance": request.url.path,
                "code": "validation_error",
                "errors": errors,
            },
            media_type=PROBLEM_CONTENT_TYPE,
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        titles = {
            401: "Authentication required",
            403: "Permission denied",
            404: "Resource not found",
            405: "Method not allowed",
            429: "Too many requests",
        }
        codes = {
            401: "unauthenticated",
            403: "permission_denied",
            404: "not_found",
            405: "method_not_allowed",
            429: "rate_limited",
        }
        code = codes.get(exc.status_code, "http_error")
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "type": f"https://cyberforge.local/problems/{code.replace('_', '-')}",
                "title": titles.get(exc.status_code, "Request failed"),
                "status": exc.status_code,
                "detail": str(exc.detail),
                "instance": request.url.path,
                "code": code,
            },
            media_type=PROBLEM_CONTENT_TYPE,
            headers=getattr(exc, "headers", None),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
        """Catch-all. No internal detail is ever leaked to the client.

        The request id is returned so a user-reported failure can be correlated
        with the logged traceback.
        """
        request_id = getattr(request.state, "request_id", None)
        logger.exception("unhandled_exception", path=request.url.path, request_id=request_id)
        return JSONResponse(
            status_code=500,
            content={
                "type": "https://cyberforge.local/problems/internal-error",
                "title": "Internal server error",
                "status": 500,
                "detail": (
                    "An unexpected error occurred. Quote the request id below when reporting it."
                ),
                "instance": request.url.path,
                "code": "internal_error",
                "request_id": request_id,
            },
            media_type=PROBLEM_CONTENT_TYPE,
        )


# --------------------------------------------------------------- OpenAPI


API_DESCRIPTION = """
**CyberForge** is a local-first cybersecurity laboratory platform — an operating
system for building, running and managing isolated security labs on one machine.

### Authentication

1. `POST /api/v1/auth/login` — exchange credentials for an access token.
2. Send `Authorization: Bearer <access_token>` on every request.
3. `POST /api/v1/auth/refresh` — rotate before the 15-minute access token expires.

Browser clients (`X-Client-Type: web`) receive the refresh token as an httpOnly
cookie and must echo the readable CSRF cookie in `X-CSRF-Token` on unsafe methods.
API clients receive the refresh token in the response body and are CSRF-exempt.

Refresh tokens are **single-use and rotating**. Presenting one twice revokes the
entire token family — the theft is detected and contained.

### Authorisation

Two independent layers: a **permission** (`resource:action`) grants access to a
class of resource; **ownership** grants access to a specific instance. A
`*:manage_all` permission overrides ownership. `GET /api/v1/auth/permissions`
publishes the full matrix so clients need not duplicate the rules.

### Errors

Every error is [RFC 9457](https://www.rfc-editor.org/rfc/rfc9457) Problem Details
served as `application/problem+json`, with a stable machine-readable `code`.

### Graceful degradation

Only PostgreSQL is a hard dependency. Redis falls back to an in-process cache,
MinIO falls back to filesystem storage, and Docker being unavailable is a normal
state — read endpoints return empty collections and writes return `503` with an
actionable message rather than a stack trace.

### AI

**Not implemented in v1.** `GET /api/v1/ai/status` always reports
`enabled: false`. Provider interfaces are defined so an implementation can be
added later without changing any existing contract.
"""

OPENAPI_TAGS = [
    {"name": "Authentication", "description": "Sign in, token rotation, sessions, RBAC discovery."},
    {
        "name": "Multi-factor authentication",
        "description": "TOTP enrolment, verification and recovery codes.",
    },
    {
        "name": "Single sign-on",
        "description": "OIDC authorization-code flow with PKCE, and provider administration.",
    },
    {"name": "Users", "description": "Account management, profiles and API keys."},
    {"name": "Teams", "description": "Group membership and shared resource budgets."},
    {
        "name": "Engagements",
        "description": (
            "The pen-testing domain: scoped engagements, targets, findings with CVSS, "
            "evidence and retests."
        ),
    },
    {
        "name": "Webhooks",
        "description": "HMAC-signed outbound event delivery with retry and auto-disable.",
    },
    {
        "name": "Operations",
        "description": "Background job queue and container-image vulnerability scanning.",
    },
    {
        "name": "Administration",
        "description": "Quotas, custom roles, session policy and audit-chain verification.",
    },
    {
        "name": "Labs",
        "description": "Lab CRUD, search, lifecycle, snapshots, templates, import/export.",
    },
    {"name": "Containers", "description": "Docker containers, images and volumes."},
    {"name": "Networks", "description": "Virtual networks, firewall rules and topology."},
    {"name": "Storage", "description": "Object storage: uploads, downloads and usage."},
    {"name": "Reports", "description": "Markdown / HTML / JSON report generation."},
    {"name": "Plugins", "description": "Plugin registry, lifecycle and local marketplace."},
    {
        "name": "System",
        "description": "Dashboard, resources, settings, notifications, audit trail.",
    },
    {
        "name": "AI (not implemented)",
        "description": "Capability discovery only — no AI ships in v1.",
    },
    {"name": "Health", "description": "Liveness and readiness probes."},
]


def _custom_openapi(app: FastAPI, settings: Settings) -> Any:
    def openapi() -> dict[str, Any]:
        if app.openapi_schema:
            return app.openapi_schema
        schema = get_openapi(
            title=f"{settings.project_name} API",
            version=settings.version,
            description=API_DESCRIPTION,
            routes=app.routes,
            tags=OPENAPI_TAGS,
            servers=[{"url": "/", "description": "This server"}],
        )
        schema["components"] = schema.get("components", {})
        schema["components"]["securitySchemes"] = {
            "BearerAuth": {
                "type": "http",
                "scheme": "bearer",
                "bearerFormat": "JWT",
                "description": "Access token from `POST /api/v1/auth/login`.",
            }
        }
        schema["security"] = [{"BearerAuth": []}]
        schema["info"]["contact"] = {"name": "CyberForge", "url": "https://cyberforge.local"}
        schema["info"]["license"] = {
            "name": "GPL-3.0-only",
            "url": "https://www.gnu.org/licenses/gpl-3.0.html",
        }
        app.openapi_schema = schema
        return schema

    return openapi


# ----------------------------------------------------------- app factory


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the ASGI application."""
    settings = settings or get_settings()
    configure_logging(settings)

    @contextlib.asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        await _startup(application, settings)
        try:
            yield
        finally:
            await _shutdown(application)

    app = FastAPI(
        title=f"{settings.project_name} API",
        version=settings.version,
        description=API_DESCRIPTION,
        openapi_url=f"{settings.api_v1_prefix}/openapi.json" if settings.docs_enabled else None,
        docs_url="/docs" if settings.docs_enabled else None,
        redoc_url="/redoc" if settings.docs_enabled else None,
        lifespan=lifespan,
        openapi_tags=OPENAPI_TAGS,
        swagger_ui_parameters={"persistAuthorization": True, "displayRequestDuration": True},
    )

    # Middleware is applied bottom-up: the last registered runs first. This one
    # is registered first so it sits innermost, closest to the router — it must
    # see `http.response.start` before any other middleware forwards it.
    app.add_middleware(UnitOfWorkMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["*"],
        expose_headers=[
            "X-Request-ID",
            "RateLimit-Limit",
            "RateLimit-Remaining",
            "RateLimit-Reset",
        ],
        max_age=600,
    )
    app.add_middleware(RateLimitMiddleware, settings=settings)
    app.add_middleware(CSRFMiddleware, settings=settings)
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.upload_max_bytes)
    if settings.metrics_enabled:
        app.add_middleware(PrometheusMiddleware, metrics_path=settings.metrics_path)
    app.add_middleware(SecurityHeadersMiddleware, settings=settings)
    app.add_middleware(RequestContextMiddleware, settings=settings)

    # Instrumented after the middleware stack so spans wrap the whole chain.
    configure_tracing(app, settings)

    _register_exception_handlers(app)
    app.include_router(api_router, prefix=settings.api_v1_prefix)
    app.openapi = _custom_openapi(app, settings)  # type: ignore[method-assign]

    # ------------------------------------------------------------- health --
    @app.get("/health", tags=["Health"], summary="Liveness probe")
    async def health() -> dict[str, Any]:
        """Cheap liveness check — proves the process is serving, nothing more."""
        return {"status": "ok", "version": settings.version}

    @app.get("/health/live", tags=["Health"], summary="Liveness probe (alias)")
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get(
        "/health/ready",
        tags=["Health"],
        summary="Readiness probe",
        description=(
            "Reports per-dependency health. Only PostgreSQL is a hard requirement: a Redis, "
            "MinIO or Docker outage yields `degraded`, not `unhealthy`."
        ),
    )
    async def ready() -> JSONResponse:
        from app.services.dashboard_service import DashboardService  # noqa: PLC0415

        async with session_scope() as session:
            payload = await DashboardService(session, get_docker(), settings=settings).health()
        code = 200 if payload["status"] in {"healthy", "degraded"} else 503
        return JSONResponse(status_code=code, content=_jsonable(payload))

    if settings.metrics_enabled:

        @app.get(
            settings.metrics_path,
            tags=["Health"],
            summary="Prometheus metrics",
            include_in_schema=False,
        )
        async def metrics() -> Any:
            return await render_metrics()

    @app.get("/", include_in_schema=False)
    async def root() -> Any:
        if settings.docs_enabled:
            return RedirectResponse("/docs")
        return {
            "name": settings.project_name,
            "version": settings.version,
            "api": settings.api_v1_prefix,
        }

    return app


def _jsonable(payload: dict[str, Any]) -> dict[str, Any]:
    from fastapi.encoders import jsonable_encoder  # noqa: PLC0415

    return jsonable_encoder(payload)  # type: ignore[no-any-return]


app = create_app()
