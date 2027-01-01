"""Money-path error-contract + metrics tests for the Zarinpal callback (Req 11.3).

Asserts the callback emits a structured money-path metric for each outcome and
no longer silently swallows exceptions: an error emits an ``outcome=error``
metric and surfaces a trace id, rather than a generic silent redirect.
"""

from typing import Any, cast

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from sootak.app.api.dependencies import get_db_session
import sootak.app.api.routers.bale_payment as bale_payment
from sootak.app.api.routers.bale_payment import router as bale_payment_router


pytestmark = pytest.mark.integration


class _FakeMetricsStore:
    def __init__(self) -> None:
        self.records: list[dict] = []

    async def record(self, *, metric_name: str, value: float, tags: dict) -> None:
        self.records.append({"metric_name": metric_name, "value": value, "tags": tags})


class _FakePaymentService:
    def __init__(self, *, result=None, exc: Exception | None = None) -> None:
        self._result = result
        self._exc = exc

    async def verify_zarinpal_callback(self, *, authority: str, status: str) -> dict[str, Any]:
        if self._exc is not None:
            raise self._exc
        return cast(dict[str, Any], self._result)


def _client(monkeypatch, *, service: _FakePaymentService) -> tuple[TestClient, _FakeMetricsStore]:
    store = _FakeMetricsStore()
    monkeypatch.setattr(bale_payment, "build_payment_service", lambda session: service)
    monkeypatch.setattr(bale_payment, "get_db_metrics_store", lambda: store)

    app = FastAPI()
    app.include_router(bale_payment_router, prefix="/v1")
    app.dependency_overrides[get_db_session] = lambda: None
    return TestClient(app, follow_redirects=False), store


def test_callback_records_completed_metric_on_success(monkeypatch) -> None:
    service = _FakePaymentService(
        result={
            "transaction_id": "txn-1",
            "status": "completed",
            "verified": True,
            "ref_id": "9988",
        }
    )
    client, store = _client(monkeypatch, service=service)

    resp = client.get("/v1/bale/payment/callback", params={"Authority": "A1", "Status": "OK"})

    assert resp.status_code == 303
    assert len(store.records) == 1
    assert store.records[0]["metric_name"] == "payment_callback"
    assert store.records[0]["tags"] == {"gateway": "zarinpal", "outcome": "completed"}


def test_callback_records_error_metric_and_does_not_swallow(monkeypatch) -> None:
    service = _FakePaymentService(exc=RuntimeError("gateway exploded"))
    client, store = _client(monkeypatch, service=service)

    resp = client.get("/v1/bale/payment/callback", params={"Authority": "A1", "Status": "OK"})

    # The user is still redirected (browser flow) but the failure is metered with
    # a trace id rather than silently discarded.
    assert resp.status_code == 303
    assert "payment=error" in resp.headers["location"]
    assert "trace_id=" in resp.headers["location"]
    assert store.records[0]["tags"] == {"gateway": "zarinpal", "outcome": "error"}
