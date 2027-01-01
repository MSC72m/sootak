"""Docker-backed FxRateRepository.set_rate upsert regression tests.

Regression: ``set_rate`` was insert-only despite its "Set or update"
docstring and the admin ``PUT /fx-rates`` upsert endpoint — a second call
for the same currency violated the PK and raised ``IntegrityError``.
"""

import pytest


@pytest.mark.billing
async def test_set_rate_updates_existing_currency(db_session) -> None:
    from sootak.modules.billing.infrastructure.repositories import FxRateRepository

    repo = FxRateRepository(db_session)
    await repo.set_rate("USD", 50000.0, source="manual")
    await repo.set_rate("USD", 51000.0, source="api")

    rates = await repo.get_all_rates()
    assert rates["USD"] == pytest.approx(51000.0)


@pytest.mark.billing
async def test_set_rate_inserts_new_currency(db_session) -> None:
    from sootak.modules.billing.infrastructure.repositories import FxRateRepository

    repo = FxRateRepository(db_session)
    await repo.set_rate("EUR", 55000.0)

    rates = await repo.get_all_rates()
    assert rates["EUR"] == pytest.approx(55000.0)
