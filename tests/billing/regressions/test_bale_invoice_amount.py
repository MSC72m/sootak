"""Regression test for Bale wallet invoice currency/amount correctness.

Covers BUG-21 — the invoice is sent with a Toman magnitude labeled as IRR (Rial), and currency
handling is inconsistent with the Zarinpal boundary (which converts Toman->Rial x10).

Assumption under test: amounts are stored in Toman; when an invoice declares currency ``IRR``
(Rial), the numeric amount must be the Rial value (Toman x10), matching the Zarinpal convention.

See docs/billing/bug-inventory-v1.md.
"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from sootak.modules.billing.infrastructure.payment_adapters import BaleWalletAdapter


pytestmark = [pytest.mark.billing, pytest.mark.payment]


async def test_bug21_bale_invoice_amount_consistent_with_currency() -> None:
    """BUG-21: a Toman amount must be converted to Rial when the invoice currency is IRR."""
    bot = AsyncMock()
    adapter = BaleWalletAdapter(bot=bot)

    await adapter.send_invoice(
        chat_id=123,
        title="Plan",
        description="Plan",
        amount=1000,  # stored Toman
        payload="txn-1",
    )

    bot.send_invoice.assert_awaited_once()
    kwargs = bot.send_invoice.await_args.kwargs
    currency = kwargs.get("currency")
    prices = kwargs.get("prices")
    sent_amount = prices[0].amount

    if currency == "IRR":  # Rial
        assert sent_amount == 10000, (
            f"invoice declares IRR (Rial) but sends {sent_amount} (raw Toman); "
            "expected 10000 Rial for 1000 Toman, consistent with the Zarinpal boundary"
        )
    else:
        # If a Toman currency code is used instead, the amount may stay 1000 — but it must not be
        # the ambiguous IRR+Toman combination the current code ships.
        assert sent_amount == 1000
