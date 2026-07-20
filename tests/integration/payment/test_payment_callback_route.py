"""Route-existence regression for the Zarinpal/Bale payment callback (Req 6.6).

The callback router was double-prefixed: ``main.py`` includes it with
``prefix=/v1`` while the router itself declared ``prefix=/v1/bale/payment``,
yielding ``/v1/v1/bale/payment/callback`` — so the callback URL configured with
Zarinpal 404'd. These tests pin the single, resolvable path and guard against
the regression returning.
"""

from __future__ import annotations

from fastapi.testclient import TestClient
import pytest

from sootak.app.api.dependencies import get_db_session
from sootak.app.api.main import app


pytestmark = [pytest.mark.payment]

CALLBACK_PATH = "/v1/bale/payment/callback"
DOUBLE_PREFIXED_PATH = "/v1/v1/bale/payment/callback"


def _registered_paths() -> set[str | None]:
    return {getattr(route, "path", None) for route in app.routes}


def test_callback_path_is_registered_and_not_double_prefixed() -> None:
    """The real callback path exists exactly once and is not double-prefixed."""
    paths = _registered_paths()
    assert CALLBACK_PATH in paths, (
        f"{CALLBACK_PATH} is not registered; bale routes = "
        f"{sorted(p for p in paths if p and 'bale' in p)}"
    )
    assert DOUBLE_PREFIXED_PATH not in paths, (
        "callback router is still double-prefixed (/v1/v1/bale/payment/callback)"
    )


def test_callback_resolves_by_route_name() -> None:
    """FastAPI resolves the callback endpoint to the correct URL."""
    assert app.url_path_for("zarinpal_callback") == CALLBACK_PATH


def test_callback_path_matches_router_and_wrong_path_404s() -> None:
    """A request to the real path is routed (422 for missing params), not 404.

    A 404 would prove the path does not resolve; a 422 proves the route matched
    and only query-param validation failed. The old double-prefixed path must
    404. The DB session dependency is overridden so no real DB is touched.
    """

    async def _fake_session():
        yield None

    app.dependency_overrides[get_db_session] = _fake_session
    try:
        client = TestClient(app)

        resolved = client.get(CALLBACK_PATH)
        assert resolved.status_code != 404, (
            f"real callback path unexpectedly 404'd: {resolved.status_code}"
        )
        assert resolved.status_code == 422, (
            f"expected 422 (missing Authority/Status), got {resolved.status_code}"
        )

        double_prefixed = client.get(DOUBLE_PREFIXED_PATH)
        assert double_prefixed.status_code == 404, (
            f"double-prefixed path should 404, got {double_prefixed.status_code}"
        )
    finally:
        app.dependency_overrides.pop(get_db_session, None)
