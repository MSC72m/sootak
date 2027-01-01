"""OpenTelemetry tracing setup (opt-in, dependency-tolerant).

``configure_tracing`` installs the global TracerProvider when an OTLP
endpoint is configured (settings field or the standard
``OTEL_EXPORTER_OTLP_ENDPOINT`` env var, which the exporter also reads);
otherwise spans are no-ops and the middleware/helper code paths cost
nothing. The current trace_id is published to a ContextVar so the JSON
log formatter and downstream queue envelopes can correlate by trace.
"""

from __future__ import annotations

import contextvars
import logging
import os
from typing import TYPE_CHECKING, Any

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased
from opentelemetry.trace import SpanKind, Status, StatusCode


if TYPE_CHECKING:

    from starlette.types import ASGIApp, Receive, Scope, Send

logger = logging.getLogger(__name__)

current_trace_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "sootak_current_trace_id", default=None
)

_configured = False


def configure_tracing(service_name: str) -> None:
    """Install the global TracerProvider if an OTLP endpoint is configured."""
    global _configured
    if _configured:
        return
    _configured = True

    from sootak.common.config import get_settings

    settings = get_settings()
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT") or settings.otel_exporter_otlp_endpoint
    if not endpoint and os.getenv("OTEL_TRACES_EXPORTER") != "console":
        logger.debug("tracing not configured (no OTLP endpoint); spans are no-ops")
        return

    ratio = min(1.0, max(0.0, float(os.getenv("OTEL_TRACES_SAMPLER_ARG", settings.otel_traces_sampler_ratio))))
    provider = TracerProvider(
        resource=Resource({"service.name": service_name, "service.namespace": "sootak"}),
        sampler=ParentBased(TraceIdRatioBased(ratio)),
    )
    if os.getenv("OTEL_TRACES_EXPORTER") == "console":
        from opentelemetry.sdk.trace.export import ConsoleSpanExporter, SimpleSpanProcessor

        provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
    else:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
    trace.set_tracer_provider(provider)
    logger.info("tracing configured", extra={"service_name": service_name})


def get_tracer(name: str) -> trace.Tracer:
    return trace.get_tracer(name)


class TracingMiddleware:
    """ASGI middleware: one server span per HTTP request + trace propagation.

    Sets the ``trace_id`` context var (consumed by JSON logging) and echoes
    it as the ``X-Trace-Id`` response header for client-side correlation.
    """

    def __init__(self, app: ASGIApp) -> None:
        self._app = app
        self._tracer = trace.get_tracer("sootak.http")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        method = str(scope.get("method", "GET"))
        path = str(scope.get("path", ""))
        with self._tracer.start_as_current_span(
            f"HTTP {method}", kind=SpanKind.SERVER
        ) as span:
            span.set_attribute("http.method", method)
            span.set_attribute("http.route", path)
            trace_id = format(span.get_span_context().trace_id, "032x")
            token = current_trace_id.set(trace_id)
            status_code: dict[str, int] = {}

            async def _send(message: Any) -> None:
                if message["type"] == "http.response.start":
                    status_code["code"] = int(message["status"])
                    headers = list(message.get("headers", []))
                    headers.append((b"x-trace-id", trace_id.encode()))
                    message = {**message, "headers": headers}
                await send(message)

            try:
                await self._app(scope, receive, _send)
                span.set_status(Status(StatusCode.OK))
            except Exception as exc:
                span.set_status(Status(StatusCode.ERROR, str(exc)))
                span.record_exception(exc)
                raise
            finally:
                if "code" in status_code:
                    span.set_attribute("http.status_code", status_code["code"])
                current_trace_id.reset(token)


__all__ = ["TracingMiddleware", "configure_tracing", "current_trace_id", "get_tracer"]
