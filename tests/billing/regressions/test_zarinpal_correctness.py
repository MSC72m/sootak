"""Regression tests for Zarinpal adapter correctness.

Covers:
* BUG-11 — Toman sent as `amount` (no x10 Rial conversion at the gateway boundary).
* BUG-12 — verification code 101 (already verified) treated as failure.
* BUG-13 — no verification that the gateway-reported amount matches the transaction amount.
* BUG-14 — ref_id not persisted to a dedicated TransactionModel column.

See docs/billing/bug-inventory-v1.md.
"""

from __future__ import annotations

from typing import Any

import pytest

from sootak.modules.billing.infrastructure.models import TransactionModel
from sootak.modules.billing.infrastructure.payment_adapters import ZarinpalAdapter
from tests.billing.regressions.conftest import read_source


pytestmark = [pytest.mark.billing, pytest.mark.payment]


class _FakeResponse:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, Any]:
        return self._payload


class _FakeHttpClient:
    """Captures the last posted JSON payload and returns a canned response."""

    def __init__(self, response_payload: dict[str, Any]) -> None:
        self.response_payload = response_payload
        self.last_json: dict[str, Any] | None = None

    async def post(self, url: str, json: dict[str, Any]) -> _FakeResponse:
        self.last_json = json
        return _FakeResponse(self.response_payload)


async def test_bug11_request_payment_converts_toman_to_rial() -> None:
    """BUG-11: 1000 Toman must be sent to Zarinpal as 10000 Rial."""
    client = _FakeHttpClient({"data": {"code": 100, "authority": "A123"}})
    adapter = ZarinpalAdapter(http_client=client)  # type: ignore[arg-type]

    await adapter.request_payment(amount=1000, description="x", callback_url="https://cb")

    assert client.last_json is not None
    assert client.last_json["amount"] == 10000, (
        f"expected Rial 10000 sent to Zarinpal, got {client.last_json['amount']} (Toman not converted)"
    )


async def test_bug12_verify_code_101_is_idempotent_success() -> None:
    """BUG-12: code 101 (already verified) must be treated as a verified success."""
    client = _FakeHttpClient({"data": {"code": 101, "ref_id": "REF-101"}})
    adapter = ZarinpalAdapter(http_client=client)  # type: ignore[arg-type]

    result = await adapter.verify_payment_legacy(authority="A123", amount=1000)

    assert result["verified"] is True, "Zarinpal code 101 (already verified) must be idempotent success"


def test_bug13_payment_flow_verifies_reported_amount() -> None:
    """BUG-13: the verify/complete path must compare the gateway-reported amount to the expected one."""
    service_src = read_source("modules/billing/application/payment_service.py")
    adapter_src = read_source("modules/billing/infrastructure/payment_adapters.py")
    combined = service_src + adapter_src
    checks_amount = any(
        tok in combined
        for tok in ("amount_mismatch", "amount mismatch", "!= transaction.amount", "amount != ")
    )
    assert checks_amount, (
        "no amount-match verification before crediting; a mismatched gateway amount would still credit"
    )


def test_bug14_transaction_has_dedicated_ref_id_column() -> None:
    """BUG-14: TransactionModel must persist the gateway ref_id in a first-class column."""
    columns = set(TransactionModel.__table__.columns.keys())
    assert "ref_id" in columns, (
        f"TransactionModel has no dedicated ref_id column (only {sorted(columns)}); "
        "ref_id currently survives only inside the payment_gateway_response JSON blob"
    )
