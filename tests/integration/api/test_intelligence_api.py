from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta

from httpx import ASGITransport, AsyncClient
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.app.api.dependencies import get_bale_auth_adapter, get_db_session
from sootak.app.api.main import app
from sootak.modules.auth.infrastructure.adapters.bale_adapter import BaleAuthAdapter
from sootak.modules.billing.infrastructure.models import (
    CreditBalanceModel,
    PlanModel,
    SubscriptionModel,
)
from sootak.modules.intelligence.infrastructure.models import (
    IntelligenceOutputModel,
    IntelligenceRunModel,
)
from sootak.modules.transcription.infrastructure.models import TranscriptionModel, UserModel
from sootak.platform.container.providers import get_publisher
from tests.factories.auth_factories import create_valid_bale_init_data


TEST_BOT_TOKEN = "1234567890:ABCdefGHIjklMNOpqrsTUVwxyz"


class _FakePublisher:
    async def publish_intelligence_run(self, **_: object) -> None:
        return None


@pytest_asyncio.fixture
async def client(db_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    async def _override_get_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_bale_auth_adapter] = lambda: BaleAuthAdapter(
        bot_token=TEST_BOT_TOKEN,
        max_init_data_age=3600,
    )
    app.dependency_overrides[get_publisher] = lambda: _FakePublisher()
    app.dependency_overrides[get_db_session] = _override_get_db

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac

    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def authed_user(db_session: AsyncSession) -> dict[str, str]:
    user_id = "bale:123456"
    user = UserModel(id=user_id, preferred_language="fa", is_active=True)
    db_session.add(user)
    await db_session.flush()

    db_session.add(
        PlanModel(
            id="plan_pro_test",
            name="Pro",
            name_fa="حرفه ای",
            tier="pro",
            credits=1000,
            price_toman=100000,
            validity_period_days=30,
            features={"ai_features_enabled": True, "ai_summary": True, "ai_tasks": True, "ai_translation": True},
            is_active=True,
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
        )
    )
    db_session.add(
        SubscriptionModel(
            id="sub_test",
            user_id=user_id,
            plan_id="plan_pro_test",
            status="active",
            started_at=datetime.now(UTC),
            expires_at=datetime.now(UTC) + timedelta(days=30),
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
        )
    )
    db_session.add(CreditBalanceModel(user_id=user_id, total_credits=500, reserved_credits=0))
    await db_session.flush()

    init_data = create_valid_bale_init_data(
        bot_token=TEST_BOT_TOKEN,
        user_id=123456,
        username="testuser",
    )
    return {"user_id": user_id, "init_data": init_data}


@pytest_asyncio.fixture
async def completed_transcription(
    db_session: AsyncSession, authed_user: dict[str, str]
) -> str:
    transcription_id = "trn_intel_test"
    db_session.add(
        TranscriptionModel(
            id=transcription_id,
            user_id=authed_user["user_id"],
            source_channel="bale",
            status="completed",
            audio_object_key="raw/test.wav",
            progress_percentage=100,
            chunk_total=1,
            chunk_done=1,
            chunk_failed=0,
            assembled_until_chunk=0,
            partial_revision=1,
            partial_text="hello world",
            raw_complete_text="Discuss roadmap. Alice should send proposal by Friday. Bob should prepare budget.",
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
            completed_at=datetime.now(UTC),
        )
    )
    await db_session.flush()
    return transcription_id


async def _exchange_token(client: AsyncClient, init_data: str) -> str:
    response = await client.post("/v1/miniapp/auth/exchange", json={"init_data": init_data})
    assert response.status_code == 200, response.text
    return response.json()["token"]


async def test_create_summary_request_authenticated(
    client: AsyncClient,
    authed_user: dict[str, str],
    completed_transcription: str,
) -> None:
    token = await _exchange_token(client, authed_user["init_data"])
    response = await client.post(
        f"/v1/transcriptions/{completed_transcription}/summary",
        headers={"Authorization": f"Bearer {token}", "Idempotency-Key": "sum-1"},
        json={"style": "short", "source": "api"},
    )

    assert response.status_code == 202, response.text
    payload = response.json()
    assert payload["output_type"] == "summary"
    assert payload["style"] == "short"
    assert payload["status"] == "queued"


async def test_create_tasks_request_authenticated(
    client: AsyncClient,
    authed_user: dict[str, str],
    completed_transcription: str,
) -> None:
    token = await _exchange_token(client, authed_user["init_data"])
    response = await client.post(
        f"/v1/transcriptions/{completed_transcription}/tasks",
        headers={"Authorization": f"Bearer {token}", "Idempotency-Key": "tasks-1"},
        json={"source": "api"},
    )

    assert response.status_code == 202, response.text
    payload = response.json()
    assert payload["output_type"] == "tasks"
    assert payload["mode"] == "default"
    assert payload["status"] == "queued"


async def test_get_completed_summary_and_tasks(
    client: AsyncClient,
    db_session: AsyncSession,
    authed_user: dict[str, str],
    completed_transcription: str,
) -> None:
    db_session.add(
        IntelligenceRunModel(
            id="air_summary_done",
            user_id=authed_user["user_id"],
            chat_id=None,
            transcription_id=completed_transcription,
            output_type="summary",
            mode="short",
            status="completed",
            source="api",
            credits_estimated=20,
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
            completed_at=datetime.now(UTC),
        )
    )
    db_session.add(
        IntelligenceRunModel(
            id="air_tasks_done",
            user_id=authed_user["user_id"],
            chat_id=None,
            transcription_id=completed_transcription,
            output_type="tasks",
            mode="default",
            status="completed",
            source="api",
            credits_estimated=25,
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
            completed_at=datetime.now(UTC),
        )
    )
    await db_session.flush()
    db_session.add(
        IntelligenceOutputModel(
            id="aio_summary_done",
            run_id="air_summary_done",
            user_id=authed_user["user_id"],
            chat_id=None,
            transcription_id=completed_transcription,
            output_type="summary",
            mode="short",
            text="Short summary text",
            payload={"schema_version": 1},
        )
    )
    db_session.add(
        IntelligenceOutputModel(
            id="aio_tasks_done",
            run_id="air_tasks_done",
            user_id=authed_user["user_id"],
            chat_id=None,
            transcription_id=completed_transcription,
            output_type="tasks",
            mode="default",
            text="- Send proposal\n- Prepare budget",
            payload={"schema_version": 1, "tasks": ["Send proposal", "Prepare budget"]},
        )
    )
    await db_session.flush()

    token = await _exchange_token(client, authed_user["init_data"])
    summary_response = await client.get(
        f"/v1/transcriptions/{completed_transcription}/summary",
        headers={"Authorization": f"Bearer {token}"},
        params={"style": "short"},
    )
    assert summary_response.status_code == 200, summary_response.text
    assert summary_response.json()["text"] == "Short summary text"

    tasks_response = await client.get(
        f"/v1/transcriptions/{completed_transcription}/tasks",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert tasks_response.status_code == 200, tasks_response.text
    tasks_payload = tasks_response.json()
    assert tasks_payload["tasks"] == ["Send proposal", "Prepare budget"]
    assert tasks_payload["text"] == "- Send proposal\n- Prepare budget"


async def test_create_translation_request_authenticated(
    client: AsyncClient,
    authed_user: dict[str, str],
    completed_transcription: str,
) -> None:
    token = await _exchange_token(client, authed_user["init_data"])
    response = await client.post(
        f"/v1/transcriptions/{completed_transcription}/translation",
        headers={"Authorization": f"Bearer {token}", "Idempotency-Key": "trans-1"},
        json={"target_language": "en", "source": "api"},
    )

    assert response.status_code == 202, response.text
    payload = response.json()
    assert payload["output_type"] == "translation"
    assert payload["target_language"] == "en"
    assert payload["status"] == "queued"


async def test_get_completed_translation(
    client: AsyncClient,
    db_session: AsyncSession,
    authed_user: dict[str, str],
    completed_transcription: str,
) -> None:
    db_session.add(
        IntelligenceRunModel(
            id="air_translation_done",
            user_id=authed_user["user_id"],
            chat_id=None,
            transcription_id=completed_transcription,
            output_type="translation",
            mode="en",
            status="completed",
            source="api",
            credits_estimated=30,
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
            completed_at=datetime.now(UTC),
        )
    )
    await db_session.flush()
    db_session.add(
        IntelligenceOutputModel(
            id="aio_translation_done",
            run_id="air_translation_done",
            user_id=authed_user["user_id"],
            chat_id=None,
            transcription_id=completed_transcription,
            output_type="translation",
            mode="en",
            text="English translation text",
            payload={"schema_version": 2, "output_type": "translation", "mode": "en"},
        )
    )
    await db_session.flush()

    token = await _exchange_token(client, authed_user["init_data"])
    response = await client.get(
        f"/v1/transcriptions/{completed_transcription}/translation",
        headers={"Authorization": f"Bearer {token}"},
        params={"target_language": "en"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["text"] == "English translation text"
    assert response.json()["target_language"] == "en"
