"""Regression test for rate-limit entitlement enforcement.

Covers BUG-17 — check_rate_limits is a stub that always allows.

See docs/billing/bug-inventory-v1.md.
"""

from __future__ import annotations

import inspect

import pytest

from sootak.modules.billing.application.entitlement_service import EntitlementService
from tests.billing.regressions.conftest import read_source


pytestmark = [pytest.mark.billing]


def test_bug17_check_rate_limits_is_implemented() -> None:
    """BUG-17: check_rate_limits must actually enforce limits, not return allowed unconditionally."""
    source = read_source("modules/billing/application/entitlement_service.py")
    assert "TODO: Implement actual rate limit" not in source, (
        "check_rate_limits is a stub (TODO) that always returns allowed=True"
    )


def test_bug17_check_rate_limits_can_reject() -> None:
    """BUG-17: the method body must contain a rejection path (raise RateLimitExceededError)."""
    src = inspect.getsource(EntitlementService.check_rate_limits)
    assert "raise RateLimitExceededError" in src, (
        "check_rate_limits never raises RateLimitExceededError -> limits are unenforced"
    )
