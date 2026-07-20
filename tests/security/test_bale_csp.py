"""Bale WebView CSP header tests (audit D4).

These lock in the *documented, accepted-risk* Content-Security-Policy applied by
``BaleCSPMiddleware``. The ``'unsafe-inline'``/``'unsafe-eval'`` directives are a
deliberate concession required by the Bale WebView (see the middleware docstring
and ``docs/release/launch-checklist-v1.md`` §1). The test also guards the
constraints that keep the blast radius small: script/connect are pinned to the
Bale origins, framing is limited to ``*.bale.ai``, and ``X-Frame-Options`` is not
emitted (it would block the required iframe embedding).
"""

from __future__ import annotations

from httpx import ASGITransport, AsyncClient
import pytest

from sootak.app.api.main import app


pytestmark = pytest.mark.security


async def _csp_header() -> str:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Any response passes through the middleware; a 404 avoids DB/broker deps.
        resp = await client.get("/__csp_probe__")
    header = resp.headers.get("Content-Security-Policy")
    assert header is not None, "CSP header must always be present"
    return header


class TestBaleWebViewCsp:
    async def test_csp_header_is_always_present(self) -> None:
        header = await _csp_header()
        assert "default-src 'self'" in header

    async def test_csp_documents_accepted_unsafe_inline_and_eval(self) -> None:
        # Accepted risk (D4): required by the Bale WebView. Locked in so any
        # future tightening is a conscious, reviewed change.
        header = await _csp_header()
        assert "'unsafe-inline'" in header
        assert "'unsafe-eval'" in header

    async def test_csp_constrains_blast_radius_to_bale_origins(self) -> None:
        header = await _csp_header()
        # scripts/connect pinned to self + the Bale origins only.
        assert "https://web.bale.ai" in header
        assert "https://tapi.bale.ai" in header
        # framing restricted to Bale.
        assert "frame-ancestors https://*.bale.ai" in header

    async def test_x_frame_options_is_not_set(self) -> None:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/__csp_probe__")
        # X-Frame-Options would block the required Bale iframe embedding.
        assert "X-Frame-Options" not in resp.headers
