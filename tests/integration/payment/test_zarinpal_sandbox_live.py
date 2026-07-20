"""Live Zarinpal v4 sandbox integration test (Wave 0 / Task 1, Req 6.7).

Proves the Zarinpal sandbox works end-to-end with a RANDOM-UUID merchant_id and no real
credentials: payment request -> StartPay confirm -> verify (code 100) -> re-verify (code 101).

These tests hit the real network (`sandbox.zarinpal.com`). They are marked ``payment`` and
auto-skip (never fail) when outbound network to the sandbox is unavailable, so the everyday
suite stays offline-friendly. The offline contract lives in ``tests/fixtures/zarinpal/`` and
``docs/payments/zarinpal-contract-v1.md``.

Run explicitly:
    uv run pytest tests/integration/payment/test_zarinpal_sandbox_live.py -m payment -s
"""

import re
import socket
import uuid

import httpx
import pytest


SANDBOX_BASE = "https://sandbox.zarinpal.com/pg/v4/payment"
SANDBOX_HOST = "sandbox.zarinpal.com"
AUTHORITY_RE = re.compile(r"^[A-Za-z0-9]{36}$")


def _sandbox_reachable() -> bool:
    """Return True if the Zarinpal sandbox TCP endpoint is reachable."""
    try:
        with socket.create_connection((SANDBOX_HOST, 443), timeout=5):
            return True
    except OSError:
        return False


requires_network = pytest.mark.skipif(
    not _sandbox_reachable(),
    reason="Zarinpal sandbox unreachable (no outbound network) — offline fixtures cover the contract",
)


@pytest.fixture
def merchant_id() -> str:
    """A random-UUID merchant_id — sandbox accepts any 36-char UUID (no real credentials)."""
    return str(uuid.uuid4())


@pytest.mark.payment
@requires_network
@pytest.mark.asyncio
async def test_sandbox_payment_request_returns_authority(merchant_id: str) -> None:
    """A sandbox payment request with a random-UUID merchant returns code 100 + a valid authority."""
    payload = {
        "merchant_id": merchant_id,
        "amount": 10_000,  # Rial (== 1000 Toman); stored Toman must be x10 at this boundary
        "description": "Sootak sandbox spike",
        "callback_url": "https://example.com/callback",
    }

    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(f"{SANDBOX_BASE}/request.json", json=payload)

    assert resp.status_code == 200, resp.text
    body = resp.json()

    # Success envelope: data is an object with code 100; errors is an empty list.
    assert body["errors"] == []
    assert body["data"]["code"] == 100, body
    authority = body["data"]["authority"]
    assert AUTHORITY_RE.match(authority), f"unexpected authority shape: {authority!r}"

    start_pay_url = f"https://sandbox.zarinpal.com/pg/StartPay/{authority}"
    print(f"\n[zarinpal-sandbox] merchant={merchant_id}")
    print(f"[zarinpal-sandbox] authority={authority}")
    print(f"[zarinpal-sandbox] StartPay={start_pay_url}")


@pytest.mark.payment
@requires_network
@pytest.mark.asyncio
async def test_sandbox_full_flow_verify_prints_ref_id(merchant_id: str) -> None:
    """Full flow: request -> StartPay OK confirm -> verify (100) -> re-verify (101, idempotent).

    Confirms the code-100 verify yields a real integer ``ref_id`` and that re-verifying the SAME
    authority returns code 101 with the SAME ref_id (the idempotency behaviour billing must honour).
    """
    amount_rial = 15_000

    async with httpx.AsyncClient(timeout=30.0, follow_redirects=False) as client:
        # 1. request
        resp = await client.post(
            f"{SANDBOX_BASE}/request.json",
            json={
                "merchant_id": merchant_id,
                "amount": amount_rial,
                "description": "Sootak sandbox full-flow spike",
                "callback_url": "https://example.com/callback",
            },
        )
        assert resp.status_code == 200, resp.text
        authority = resp.json()["data"]["authority"]

        # 2. StartPay page -> extract the sandbox "Approve (OK)" confirmation link.
        # The sandbox intermittently 5xx's on the StartPay GET (same documented
        # variance as re-verify, design.md §8); treat that as sandbox-unavailable
        # and skip rather than fail — the offline fixtures cover the contract.
        start_page = await client.get(
            f"https://sandbox.zarinpal.com/pg/StartPay/{authority}",
            headers={"User-Agent": "Mozilla/5.0"},
        )
        if start_page.status_code >= 500:
            pytest.skip(
                f"Sandbox StartPay returned HTTP {start_page.status_code} (known sandbox "
                "variance); StartPay/verify contract captured offline in tests/fixtures/zarinpal/"
            )
        assert start_page.status_code == 200, start_page.text
        ok_match = re.search(
            r'(https?://[^"\']*?/pg/verify/[^"\']*?status=OK)', start_page.text
        )
        if not ok_match:
            pytest.skip("Sandbox StartPay page format changed; cannot drive OK confirm automatically")
        ok_url = ok_match.group(1).replace("http://", "https://")

        # 3. Confirm payment as the payer. Sandbox redirects to callback_url with Authority+Status.
        confirm = await client.get(ok_url, headers={"User-Agent": "Mozilla/5.0"})
        # Redirect target is example.com (404 there), but the redirect Location carries the params.
        assert confirm.status_code in (200, 302, 404), confirm.status_code

        # 4. verify #1 -> code 100 with a real ref_id
        verify1 = await client.post(
            f"{SANDBOX_BASE}/verify.json",
            json={"merchant_id": merchant_id, "amount": amount_rial, "authority": authority},
        )
        assert verify1.status_code == 200, verify1.text
        data1 = verify1.json()["data"]
        assert data1["code"] == 100, verify1.text
        ref_id = data1["ref_id"]
        assert isinstance(ref_id, int), f"expected integer ref_id, got {ref_id!r}"
        assert ref_id > 0, f"expected positive ref_id, got {ref_id!r}"

        # 5. verify #2 (same authority) -> code 101, SAME ref_id (idempotent success).
        # The sandbox intermittently returns HTTP 500 on re-verify (documented variance in
        # design.md §8). The 101 contract is captured in tests/fixtures/zarinpal/; if the
        # sandbox misbehaves here we skip rather than fail the spike.
        verify2 = await client.post(
            f"{SANDBOX_BASE}/verify.json",
            json={"merchant_id": merchant_id, "amount": amount_rial, "authority": authority},
        )
        if verify2.status_code != 200:
            print(f"\n[zarinpal-sandbox] verify#1 code=100 ref_id={ref_id}")
            pytest.skip(
                f"Sandbox re-verify returned HTTP {verify2.status_code} (known sandbox variance); "
                "code-101 idempotency captured offline in tests/fixtures/zarinpal/"
            )
        data2 = verify2.json()["data"]
        assert data2["code"] == 101, verify2.text
        assert data2["ref_id"] == ref_id, "re-verify must return the same ref_id (no double-charge)"

    print(f"\n[zarinpal-sandbox] merchant={merchant_id} authority={authority}")
    print(f"[zarinpal-sandbox] verify#1 code=100 ref_id={ref_id}")
    print(f"[zarinpal-sandbox] verify#2 code=101 ref_id={data2['ref_id']} (idempotent)")
