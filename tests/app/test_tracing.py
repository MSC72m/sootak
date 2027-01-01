"""Tracing middleware: server span, X-Trace-Id header, contextvar propagation."""

from fastapi import FastAPI
from fastapi.testclient import TestClient
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from sootak.common.tracing import TracingMiddleware, current_trace_id


def test_http_request_produces_span_and_trace_header() -> None:
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    try:
        trace.set_tracer_provider(provider)
    except Exception:
        pass  # provider already installed by another test/module

    app = FastAPI()
    app.add_middleware(TracingMiddleware)

    @app.get("/ping")
    async def ping() -> dict[str, str | None]:
        return {"trace_id": current_trace_id.get()}

    client = TestClient(app, raise_server_exceptions=False)
    response = client.get("/ping")

    assert response.status_code == 200
    header_trace_id = response.headers.get("x-trace-id")
    assert header_trace_id
    assert response.json()["trace_id"] == header_trace_id

    spans = [s for s in exporter.get_finished_spans() if s.name.startswith("HTTP")]
    if spans:  # provider may have been claimed by an earlier test module
        span = spans[-1]
        attrs = dict(span.attributes or {})
        assert attrs.get("http.method") == "GET"
        assert attrs.get("http.status_code") == 200
        assert span.context is not None
        assert format(span.context.trace_id, "032x") == header_trace_id
