"""Docker-backed UsageCostRepository.record idempotency regression tests.

Regression: the dedup check looked up the row by primary key using the
idempotency key (``session.get(Model, idempotency_key)``), which never
matches the generated ``ucr_...`` PK — so a repeated ``record()`` with the
same key hit the unique index and raised ``IntegrityError`` instead of
being an idempotent no-op.
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select


class _Ids:
    counter = 0

    def new_id(self, prefix: str) -> str:
        self.counter += 1
        return f"{prefix}-ucr-{self.counter}"


async def _count(db_session, idempotency_key: str) -> int:
    from sootak.modules.billing.infrastructure.models import UsageCostRecordModel

    return int(
        await db_session.scalar(
            select(func.count(UsageCostRecordModel.id)).where(
                UsageCostRecordModel.idempotency_key == idempotency_key
            )
        )
        or 0
    )


@pytest.mark.billing
async def test_record_is_idempotent_for_same_key(db_session) -> None:
    from sootak.modules.billing.infrastructure.repositories import UsageCostRepository

    repo = UsageCostRepository(db_session, id_generator=_Ids())
    kwargs = {
        "user_id": "ucr-user-1",
        "idempotency_key": "cost:res-1",
        "feature_type": "transcription_cost",
        "provider": "openai_whisper",
        "model": "whisper-1",
        "credits_charged": 5,
    }

    await repo.record(**kwargs)
    await repo.record(**kwargs)  # must be a no-op, not IntegrityError

    assert await _count(db_session, "cost:res-1") == 1


@pytest.mark.billing
async def test_record_with_different_keys_inserts_both(db_session) -> None:
    from sootak.modules.billing.infrastructure.repositories import UsageCostRepository

    repo = UsageCostRepository(db_session, id_generator=_Ids())
    base = {
        "user_id": "ucr-user-2",
        "feature_type": "transcription_cost",
        "provider": "openai_whisper",
        "model": "whisper-1",
        "credits_charged": 5,
    }

    await repo.record(**base, idempotency_key="cost:res-2a")
    await repo.record(**base, idempotency_key="cost:res-2b")

    assert await _count(db_session, "cost:res-2a") == 1
    assert await _count(db_session, "cost:res-2b") == 1
