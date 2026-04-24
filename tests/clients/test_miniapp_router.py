import pytest

from sootak.app.api.routers.miniapp import miniapp_dashboard


@pytest.mark.asyncio
async def test_miniapp_dashboard_history_view_contains_sections() -> None:
    response = await miniapp_dashboard(
        view="history",
        transcription_id="trn_1",
        user_id="usr_1",
    )
    body = response.body.decode("utf-8")
    assert response.status_code == 200
    assert "Sootak Mini App (Simplified Demo)" in body
    assert "History & Export" in body
    assert "trn_1" in body


@pytest.mark.asyncio
async def test_miniapp_dashboard_billing_view_is_switchable() -> None:
    response = await miniapp_dashboard(
        view="billing",
        transcription_id=None,
        user_id=None,
    )
    body = response.body.decode("utf-8")
    assert "Billing & Usage" in body
    assert "guest" in body
