"""Regression test for central pricing (no hardcoded prices).

Covers BUG-16 — hardcoded top-up prices in payment_service and the miniapp router.

See docs/billing/bug-inventory-v1.md.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from sootak.common.ids import new_id
from sootak.modules.billing.application.payment_service import PaymentService
from sootak.modules.billing.domain.entities import SubscriptionRequiredError
from sootak.modules.billing.domain.ports import PaymentInitiationResult
from sootak.modules.billing.infrastructure.repositories import TransactionRepository
from sootak.platform.container.billing_adapters import (
    build_payment_service,
    build_transaction_repository,
)
from tests.billing.regressions.conftest import read_source, seed_user
from tests.factories.billing_factories import create_test_plan, create_test_subscription


if TYPE_CHECKING:
    from sootak.modules.billing.domain.ports import PaymentInitiationRequest


pytestmark = [pytest.mark.billing, pytest.mark.payment]


class _FakeZarinpalGateway:
    """Fake for the *un-owned* Zarinpal boundary (mocking-allowed per Req 10.5)."""

    def get_gateway_name(self) -> str:
        return "zarinpal"

    def supports_pre_checkout(self) -> bool:
        return False

    async def initiate_payment(
        self, request: PaymentInitiationRequest
    ) -> PaymentInitiationResult:
        # Echo the requested amount back so the test can assert the charged
        # amount is exactly what the pricing source produced.
        return PaymentInitiationResult(
            success=True,
            transaction_id=request.transaction_id,
            gateway_payment_id=f"authority-{request.amount}",
            payment_url="https://sandbox.zarinpal/pay",
        )

    async def verify_payment(self, request):  # pragma: no cover - unused here
        raise NotImplementedError

    async def handle_callback(self, request):  # pragma: no cover - unused here
        raise NotImplementedError


def test_bug16_top_up_prices_not_hardcoded_in_payment_service() -> None:
    """BUG-16: initiate_zarinpal_top_up must not embed a literal price table."""
    source = read_source("modules/billing/application/payment_service.py")
    assert "top_up_prices = {" not in source, (
        "payment_service hardcodes top_up_prices; prices must come from a single source of truth"
    )


def test_bug16_top_up_prices_not_hardcoded_in_miniapp_router() -> None:
    """BUG-16: the miniapp /plans endpoint must not embed a second literal price table."""
    source = read_source("app/api/routers/miniapp_billing.py")
    normalized = source.replace(" ", "")
    assert "price_toman=12000" not in normalized, (
        "miniapp_billing hardcodes top-up prices; this duplicates and can diverge from the charged price"
    )


async def test_bug16_top_up_amount_comes_from_config_and_reflects_changes(
    harness_db_session,
) -> None:
    """BUG-16 (behavior): the charged top-up amount is read from the single config source.

    Changing ``billing_top_up_options`` changes the amount persisted on the
    transaction (single source of truth), and an amount not present in config is
    rejected — proving there is no separate hardcoded price table.
    """
    session = harness_db_session
    user_id = f"bale:topup-price-{new_id('u')}"
    await seed_user(session, user_id)

    service = build_payment_service(
        session, zarinpal_adapter=_FakeZarinpalGateway()
    )
    txn_repo = build_transaction_repository(session)
    original_options = service._settings.billing_top_up_options

    # Top-ups are intentionally unavailable before a subscription is active/grace.
    with pytest.raises(SubscriptionRequiredError):
        await service.initiate_zarinpal_top_up(user_id=user_id, credits=100)

    plan = create_test_plan(plan_id=f"pricing-{new_id('plan')}")
    subscription = create_test_subscription(user_id=user_id, plan_id=plan.id)
    session.add_all([plan, subscription])
    await session.flush()

    try:
        # Initial config price is honoured.
        service._settings.billing_top_up_options = {100: 12000, 500: 55000}
        result = await service.initiate_zarinpal_top_up(user_id=user_id, credits=100)
        txn = await txn_repo.get_transaction(result["transaction_id"])
        assert txn is not None
        assert txn.amount_toman == 12000, (
            f"top-up amount {txn.amount_toman} did not come from config (expected 12000)"
        )

        # Change the config -> the charged amount reflects the new price.
        service._settings.billing_top_up_options = {100: 99000}
        result2 = await service.initiate_zarinpal_top_up(user_id=user_id, credits=100)
        txn2 = await txn_repo.get_transaction(result2["transaction_id"])
        assert txn2 is not None
        assert txn2.amount_toman == 99000, (
            f"config price change not reflected: charged {txn2.amount_toman} (expected 99000)"
        )

        # An amount not in config is rejected (no fallback hardcoded table).
        with pytest.raises(ValueError, match="Unsupported top-up credit amount"):
            await service.initiate_zarinpal_top_up(user_id=user_id, credits=500)
    finally:
        service._settings.billing_top_up_options = original_options
