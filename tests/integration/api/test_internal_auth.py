"""Security/integration tests for the internal bale-token auth endpoint.

Covers hardening of ``POST /v1/internal/auth/bale-token`` (Task 25, Wave 5 P0):
- empty ``X-Internal-Bale-Token`` header is rejected (401)
- wrong shared secret is rejected (401)
- correct shared secret is accepted (200)
- when ``BALE_BOT_TOKEN`` is unset (empty) the route authenticates no one
  (fail-closed, even for an empty header that would previously match the
  empty default via a non-constant-time ``!=`` comparison)

The shared-secret comparison must be constant-time (``hmac.compare_digest``).

The token-issuance side effect (``AuthService.issue_token_for_user``) and the DB
session are un-owned by this task (Task 24 owns the auth dependency), so they are
substituted with lightweight fakes; the behavior under test is the auth gate.
"""

from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from sootak.app.api.dependencies import get_auth_service, get_db_session
from sootak.app.api.main import app
from sootak.app.api.routers.internal_auth import _verify_internal_token
from sootak.common.config import get_settings


CONFIGURED_SECRET = "1234567890:ABCdefGHIjklMNOpqrsTUVwxyz"
INTERNAL_HEADER = "X-Internal-Bale-Token"


class _FakeAuthService:
    """Minimal stand-in for AuthService.issue_token_for_user."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def issue_token_for_user(
        self, *, provider_user_id: str, provider_name: str, session: object
    ) -> tuple[str, str]:
        self.calls.append((provider_user_id, provider_name))
        return (f"{provider_name}:{provider_user_id}", "issued-token")


def _make_client(bot_token: str) -> tuple[TestClient, _FakeAuthService]:
    fake_auth = _FakeAuthService()
    app.dependency_overrides[get_settings] = lambda: SimpleNamespace(
        bale_bot_token=bot_token
    )
    app.dependency_overrides[get_auth_service] = lambda: fake_auth
    app.dependency_overrides[get_db_session] = lambda: None
    client = TestClient(app)
    return client, fake_auth


@pytest.fixture
def configured_client():
    client, fake_auth = _make_client(CONFIGURED_SECRET)
    try:
        yield client, fake_auth
    finally:
        app.dependency_overrides.clear()


@pytest.fixture
def unset_token_client():
    client, fake_auth = _make_client("")
    try:
        yield client, fake_auth
    finally:
        app.dependency_overrides.clear()


@pytest.mark.security
@pytest.mark.integration
class TestInternalBaleTokenAuthGate:
    def test_empty_header_rejected(self, configured_client) -> None:
        client, fake_auth = configured_client
        response = client.post(
            "/v1/internal/auth/bale-token",
            json={"bale_user_id": "42"},
            headers={INTERNAL_HEADER: ""},
        )
        assert response.status_code == 401
        assert fake_auth.calls == []

    def test_missing_header_rejected(self, configured_client) -> None:
        client, fake_auth = configured_client
        response = client.post(
            "/v1/internal/auth/bale-token",
            json={"bale_user_id": "42"},
        )
        # Fail-closed: no valid secret provided must not authenticate.
        assert response.status_code == 401
        assert fake_auth.calls == []

    def test_wrong_secret_rejected(self, configured_client) -> None:
        client, fake_auth = configured_client
        response = client.post(
            "/v1/internal/auth/bale-token",
            json={"bale_user_id": "42"},
            headers={INTERNAL_HEADER: "not-the-secret"},
        )
        assert response.status_code == 401
        assert fake_auth.calls == []

    def test_correct_secret_accepted(self, configured_client) -> None:
        client, fake_auth = configured_client
        response = client.post(
            "/v1/internal/auth/bale-token",
            json={"bale_user_id": "42"},
            headers={INTERNAL_HEADER: CONFIGURED_SECRET},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["user_id"] == "bale:42"
        assert body["token"] == "issued-token"
        assert fake_auth.calls == [("42", "bale")]

    def test_unset_bot_token_rejects_empty_header(self, unset_token_client) -> None:
        client, fake_auth = unset_token_client
        response = client.post(
            "/v1/internal/auth/bale-token",
            json={"bale_user_id": "42"},
            headers={INTERNAL_HEADER: ""},
        )
        assert response.status_code == 401
        assert fake_auth.calls == []

    def test_unset_bot_token_rejects_any_value(self, unset_token_client) -> None:
        client, fake_auth = unset_token_client
        response = client.post(
            "/v1/internal/auth/bale-token",
            json={"bale_user_id": "42"},
            headers={INTERNAL_HEADER: "anything"},
        )
        assert response.status_code == 401
        assert fake_auth.calls == []


@pytest.mark.security
class TestVerifyInternalToken:
    """Unit-level checks on the constant-time verification helper."""

    def test_rejects_when_expected_empty(self) -> None:
        assert _verify_internal_token("anything", "") is False
        assert _verify_internal_token("", "") is False
        assert _verify_internal_token(None, "") is False

    def test_rejects_when_expected_whitespace_only(self) -> None:
        assert _verify_internal_token("   ", "   ") is False

    def test_rejects_when_provided_empty_or_none(self) -> None:
        assert _verify_internal_token("", CONFIGURED_SECRET) is False
        assert _verify_internal_token(None, CONFIGURED_SECRET) is False

    def test_rejects_wrong_secret(self) -> None:
        assert _verify_internal_token("wrong", CONFIGURED_SECRET) is False

    def test_accepts_matching_secret(self) -> None:
        assert _verify_internal_token(CONFIGURED_SECRET, CONFIGURED_SECRET) is True
