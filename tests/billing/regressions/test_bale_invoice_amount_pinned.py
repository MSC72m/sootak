"""Amount-pinning regression for the Bale wallet invoice (currency + unit).

Verified against the REAL Bale payment docs (https://docs.bale.ai/#پرداخت):

* ``LabeledPrice.amount`` — "قیمت محصول در واحد ریال (عدد صحیح)"
  → the product price **in Rial**, a whole integer (no sub-unit / exponent).
* ``PreCheckoutQuery.currency`` / ``SuccessfulPayment.currency`` —
  "واحد قیمت. ریال (IRR)" → the currency unit is **Rial (IRR)**.

Conclusion: Bale expects ``currency="IRR"`` with ``amount`` expressed in **whole
Rial**. Sootak stores prices in **Toman**, so the adapter converts Toman → Rial
by x10 (``TOMAN_TO_RIAL``) at the gateway boundary. That conversion is CORRECT.

Why this test exists (beyond the existing behavior tests): the integration test
``test_invoice_sent_in_rial_matching_declared_currency`` asserts
``amount == price_toman * TOMAN_TO_RIAL`` — using the constant on *both* sides,
so silently changing ``TOMAN_TO_RIAL`` (or dropping the conversion) would NOT be
caught. This test pins **hard literal** Rial amounts for known plans, end-to-end
through :class:`PaymentService` and the real Docker-backed database, with the
un-owned Bale bot API as the only mock. If the unit/exponent ever drifts from the
documented Rial contract, the literals below fail.

See docs/payments/bale-contract-v1.md and docs/billing/bug-inventory-v1.md (BUG-21).
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock

import pytest

from sootak.modules.billing.infrastructure.payment_adapters import (
    BALE_INVOICE_CURRENCY,
    BaleWalletAdapter,
)
from sootak.platform.container.billing_adapters import build_payment_service
from tests.billing.regressions.conftest import seed_user
from tests.factories.billing_factories import create_basic_plan, create_pro_plan


# These are intentionally non-canonical IDs: the harness already seeds the
# canonical plans, while the exact price fixtures remain pinned below.


if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


pytestmark = [pytest.mark.billing, pytest.mark.payment]


# Documented Bale contract pinned as literals so it cannot silently regress.
# basic_plan.price_toman == 50_000 Toman  -> 500_000 Rial
# pro_plan.price_toman   == 200_000 Toman -> 2_000_000 Rial
_EXPECTED_RIAL_BY_PLAN_ID = {
    "pin_basic": 500_000,
    "pin_pro": 2_000_000,
}


@pytest.mark.parametrize(
    ("plan_factory", "plan_id", "expected_toman", "expected_rial"),
    [
        (create_basic_plan, "pin_basic", 50_000, 500_000),
        (create_pro_plan, "pin_pro", 200_000, 2_000_000),
    ],
)
async def test_bale_invoice_amount_pinned_to_documented_rial_unit(
    harness_db_session: AsyncSession,
    plan_factory,
    plan_id: str,
    expected_toman: int,
    expected_rial: int,
) -> None:
    """The invoice declares IRR and carries the exact documented Rial amount.

    End-to-end: ``initiate_bale_wallet_payment`` creates the transaction in the
    real DB and drives the (mocked, un-owned) Bale bot ``send_invoice``. We assert
    the *observable outcome* handed to Bale — currency ``IRR`` and a hard literal
    Rial amount — matches the documented contract for a known plan.
    """
    session = harness_db_session
    user_id = f"bale:pin-{plan_id}"
    await seed_user(session, user_id)

    plan = plan_factory()
    plan.id = plan_id
    session.add(plan)
    await session.flush()
    assert plan.price_toman == expected_toman  # guard the fixture assumption

    bot = MagicMock()
    bot.send_invoice = AsyncMock()
    bot.answer_pre_checkout_query = AsyncMock()
    adapter = BaleWalletAdapter(bot=bot)

    service = build_payment_service(session, bale_wallet_adapter=adapter)
    await service.initiate_bale_wallet_payment(
        user_id=user_id,
        chat_id=987654321,
        plan_id=plan.id,
    )

    bot.send_invoice.assert_awaited_once()
    kwargs = bot.send_invoice.await_args.kwargs

    # Documented contract: currency unit is Rial (IRR).
    assert kwargs["currency"] == BALE_INVOICE_CURRENCY == "IRR"

    # Documented contract: LabeledPrice.amount is the price in whole Rial.
    # Pinned as a literal so a change to TOMAN_TO_RIAL (or dropping the
    # conversion) is caught even though both are "internally consistent".
    sent_amount = kwargs["prices"][0].amount
    assert sent_amount == expected_rial == _EXPECTED_RIAL_BY_PLAN_ID[plan_id], (
        f"{plan_id}: invoice amount {sent_amount} Rial does not match the "
        f"documented Rial unit (expected {expected_rial} for {expected_toman} Toman)"
    )
    # And the Rial amount is exactly 10x the stored Toman price.
    assert sent_amount == plan.price_toman * 10
