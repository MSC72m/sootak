"""Regression tests for idempotent, atomic payment completion.

Covers:
* BUG-15 — no concurrent-callback row lock; mid-op commits -> double credit on duplicate callbacks.
* BUG-18 — payment_worker uses `transaction.credits_added.value` (int has no `.value`) -> crash.

See docs/billing/bug-inventory-v1.md.
"""

from __future__ import annotations

import pytest

from sootak.modules.billing.domain.entities import Transaction
from sootak.modules.billing.domain.enums import (
    PaymentMethod,
    TransactionStatus,
    TransactionType,
)
from tests.billing.regressions.conftest import read_source


pytestmark = [pytest.mark.billing, pytest.mark.payment]


def test_bug18_transaction_credits_added_is_a_plain_int() -> None:
    """BUG-18: credits_added is an int; payment_worker's `.value` access must not exist."""
    txn = Transaction(
        id="t1",
        user_id="u1",
        type=TransactionType.TOP_UP,
        amount_toman=1000,
        credits_added=100,
        payment_method=PaymentMethod.ZARINPAL,
        status=TransactionStatus.PENDING,
    )
    assert isinstance(txn.credits_added, int)
    assert not hasattr(txn.credits_added, "value"), "credits_added is an int; `.value` would crash"

    worker_src = read_source("modules/billing/workers/payment_worker.py")
    assert "credits_added.value" not in worker_src, (
        "payment_worker references transaction.credits_added.value which raises AttributeError"
    )


def test_bug15_completion_path_uses_row_locking() -> None:
    """BUG-15: verify/complete must lock the transaction row for exactly-once completion."""
    source = read_source("modules/billing/application/payment_service.py")
    assert "with_for_update" in source, (
        "verify_zarinpal_callback / handle_successful_payment read the transaction without "
        "SELECT ... FOR UPDATE; concurrent callbacks both see PENDING and double-credit"
    )


def test_bug15_transaction_lookup_supports_locking() -> None:
    """BUG-15: the transaction repository must offer a locked read for the completion path."""
    source = read_source("modules/billing/infrastructure/repositories.py")
    assert "with_for_update" in source, (
        "TransactionRepository has no locked read (with_for_update) to serialize concurrent callbacks"
    )
