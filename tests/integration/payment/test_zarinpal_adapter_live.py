"""Live Zarinpal sandbox test driving OUR ZarinpalAdapter (not raw HTTP).

Uses Zarinpal's official sandbox with a random-UUID merchant_id — the
sandbox accepts any 36-char UUID, so no real merchant account/KYC is
needed. Flow: adapter.request_payment -> StartPay OK confirm (as payer)
-> adapter.verify_payment_legacy (code 100 + ref_id) -> wrong-amount
verify is rejected. Network-gated like the raw-contract live test.
"""

from __future__ import annotations

import re
import socket
import uuid

import httpx
import pytest

from sootak.common.config import get_settings
from sootak.modules.billing.infrastructure.payment_adapters import ZarinpalAdapter


def _sandbox_reachable() -> bool:
    try:
        with socket.create_connection(("sandbox.zarinpal.com", 443), timeout=5):
            return True
    except OSError:
        return False


pytestmark = [
    pytest.mark.payment,
    pytest.mark.live,
    pytest.mark.skipif(
        not _sandbox_reachable(),
        reason="Zarinpal sandbox unreachable (no outbound network)",
    ),
]


@pytest.fixture
def sandbox_adapter(monkeypatch: pytest.MonkeyPatch) -> ZarinpalAdapter:
    settings = get_settings()
    monkeypatch.setattr(settings, "zarinpal_merchant_id", str(uuid.uuid4()))
    monkeypatch.setattr(settings, "zarinpal_sandbox", True)
    return ZarinpalAdapter()


async def _confirm_as_payer(payment_url: str) -> None:
    """Drive the sandbox payer confirmation, retrying transient 5xx (known variance)."""
    import asyncio

    async with httpx.AsyncClient(timeout=30.0, follow_redirects=False) as client:
        for _attempt in range(3):
            page = await client.get(payment_url, headers={"User-Agent": "Mozilla/5.0"})
            if page.status_code >= 500:
                await asyncio.sleep(1.0)
                continue
            assert page.status_code == 200, page.text
            match = re.search(r'(https?://[^"\']*?/pg/verify/[^"\']*?status=OK)', page.text)
            if not match:
                pytest.skip("Sandbox StartPay page format changed; cannot auto-confirm")
            ok_url = match.group(1).replace("http://", "https://")
            confirm = await client.get(ok_url, headers={"User-Agent": "Mozilla/5.0"})
            if confirm.status_code >= 500:
                await asyncio.sleep(1.0)
                continue
            return
        pytest.skip("Sandbox payer-confirm repeatedly 5xx — known sandbox variance")


@pytest.mark.asyncio
async def test_adapter_full_sandbox_flow(sandbox_adapter: ZarinpalAdapter) -> None:
    result = await sandbox_adapter.request_payment(
        amount=1500,  # Toman -> 15000 Rial at the gateway boundary
        description="Sootak adapter live sandbox test",
        callback_url="https://example.com/callback",
    )
    authority = result["authority"]
    assert re.fullmatch(r"[A-Za-z0-9]{36}", authority)
    assert result["payment_url"].startswith("https://sandbox.zarinpal.com/pg/StartPay/")

    await _confirm_as_payer(result["payment_url"])

    verified = await sandbox_adapter.verify_payment_legacy(authority=authority, amount=1500)
    assert verified["verified"] is True
    assert isinstance(verified["ref_id"], int)

    # Wrong amount must NOT verify (amount is part of the signed request).
    wrong = await sandbox_adapter.verify_payment_legacy(authority=authority, amount=1501)
    assert wrong["verified"] is False
