# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""OpenTelemetry distributed tracing.

Off by default. When enabled, spans cover the HTTP request, the database calls
beneath it, and the Docker operations a lifecycle action performs — which is
where time actually goes in this application.

The request id already threaded through logs is attached to every span, so a
log line and a trace can be correlated without a separate correlation scheme.

All OpenTelemetry imports are lazy: an installation with tracing disabled must
not pay their import cost or memory, consistent with the low-idle-footprint
requirement (ADR-0009).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from app.core.config import Settings, get_settings
from app.core.logging import get_logger

if TYPE_CHECKING:
    from fastapi import FastAPI

logger = get_logger(__name__)

_initialised = False


def configure_tracing(app: FastAPI, settings: Settings | None = None) -> bool:
    """Install tracing. Returns whether it was enabled.

    Failure here is never fatal: an unreachable collector must not stop the
    platform serving requests.
    """
    global _initialised  # noqa: PLW0603 — process-wide, initialised once
    settings = settings or get_settings()

    if not settings.tracing_enabled or _initialised:
        return False

    try:
        from opentelemetry import trace  # noqa: PLC0415
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import (  # noqa: PLC0415
            OTLPSpanExporter,
        )
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor  # noqa: PLC0415
        from opentelemetry.sdk.resources import Resource  # noqa: PLC0415
        from opentelemetry.sdk.trace import TracerProvider  # noqa: PLC0415
        from opentelemetry.sdk.trace.export import BatchSpanProcessor  # noqa: PLC0415
        from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased  # noqa: PLC0415
    except ImportError as exc:
        logger.warning(
            "tracing_dependencies_missing",
            error=str(exc),
            hint="pip install 'cyberforge-backend[tracing]'",
        )
        return False

    try:
        resource = Resource.create(
            {
                "service.name": settings.service_name,
                "service.version": settings.version,
                "deployment.environment": settings.env.value,
            }
        )
        # ParentBased keeps a trace whole: if an upstream service sampled a
        # request, we sample our part of it too, rather than producing a
        # trace with holes in it.
        provider = TracerProvider(
            resource=resource,
            sampler=ParentBased(TraceIdRatioBased(settings.tracing_sample_ratio)),
        )

        if settings.otlp_endpoint:
            provider.add_span_processor(
                BatchSpanProcessor(OTLPSpanExporter(endpoint=settings.otlp_endpoint))
            )
        else:
            logger.warning(
                "tracing_enabled_without_endpoint",
                hint="Set CYBERFORGE_OTLP_ENDPOINT; spans are being generated but not exported.",
            )

        trace.set_tracer_provider(provider)

        FastAPIInstrumentor.instrument_app(
            app,
            # Health and metrics dominate span volume and carry no information.
            excluded_urls="health,health/live,health/ready,metrics",
        )

        try:
            from opentelemetry.instrumentation.sqlalchemy import (  # noqa: PLC0415
                SQLAlchemyInstrumentor,
            )

            from app.db.session import get_engine  # noqa: PLC0415

            SQLAlchemyInstrumentor().instrument(engine=get_engine().sync_engine)
        except Exception as exc:  # noqa: BLE001 — DB spans are a bonus, not required
            logger.warning("sqlalchemy_tracing_unavailable", error=str(exc))

        _initialised = True
        logger.info(
            "tracing_enabled",
            endpoint=settings.otlp_endpoint or "(none)",
            sample_ratio=settings.tracing_sample_ratio,
        )
        return True
    except Exception as exc:  # noqa: BLE001 — never let telemetry break serving
        logger.error("tracing_setup_failed", error=str(exc))
        return False


def get_tracer(name: str = "cyberforge") -> Any:
    """Return a tracer, or a no-op when tracing is disabled."""
    try:
        from opentelemetry import trace  # noqa: PLC0415

        return trace.get_tracer(name)
    except ImportError:
        return _NoopTracer()


class _NoopSpan:
    def __enter__(self) -> _NoopSpan:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def set_attribute(self, key: str, value: object) -> None:
        return None

    def record_exception(self, exception: BaseException) -> None:
        return None


class _NoopTracer:
    """Used when OpenTelemetry is not installed, so call sites need no guard."""

    def start_as_current_span(self, name: str, **kwargs: object) -> _NoopSpan:
        return _NoopSpan()


def add_span_attributes(**attributes: Any) -> None:
    """Attach attributes to the current span, if there is one."""
    try:
        from opentelemetry import trace  # noqa: PLC0415

        span = trace.get_current_span()
        if span is not None and span.is_recording():
            for key, value in attributes.items():
                span.set_attribute(
                    key, value if isinstance(value, (str, int, float, bool)) else str(value)
                )
    except Exception:  # noqa: BLE001 — telemetry must never raise into business logic
        return


def shutdown_tracing() -> None:
    """Flush pending spans on shutdown."""
    global _initialised  # noqa: PLW0603
    if not _initialised:
        return
    try:
        from opentelemetry import trace  # noqa: PLC0415

        provider = trace.get_tracer_provider()
        if hasattr(provider, "shutdown"):
            provider.shutdown()
    except Exception as exc:  # noqa: BLE001
        logger.warning("tracing_shutdown_failed", error=str(exc))
    finally:
        _initialised = False
