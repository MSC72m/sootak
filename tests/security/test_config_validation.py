"""Fail-fast configuration/secret validation tests (Req 11.1 / audit F1).

These assert the observable startup contract: in ``app_env=prod`` the app must
refuse to start with insecure default secrets, and the error must clearly name
every problem. Settings are constructed with explicit kwargs (``_env_file=None``)
so the assertions are independent of any ambient environment.
"""

import pytest

from sootak.common.config import (
    ConfigValidationError,
    Settings,
    collect_critical_config_problems,
    validate_critical_config,
)


pytestmark = pytest.mark.security


def _settings(**overrides) -> Settings:
    base = {
        "app_env": "prod",
        "jwt_secret": "change-me-in-production",
        "bale_bot_token": "",
        "zarinpal_sandbox": True,
        "zarinpal_merchant_id": "",
        "postgres_dsn": "postgresql+asyncpg://postgres:postgres@localhost:5432/sootak",
        "rabbitmq_url": "amqp://admin:admin@localhost:5672/",
        "s3_access_key_id": "minioadmin",
        "s3_secret_access_key": "minioadmin",
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)


def _secure_prod(**overrides) -> Settings:
    return _settings(
        jwt_secret="a-very-strong-random-secret-value",
        bale_bot_token="123:realtoken",
        postgres_dsn="postgresql+asyncpg://sootak:s3cret@db:5432/sootak",
        rabbitmq_url="amqp://sootak:s3cret@rabbit:5672/",
        s3_access_key_id="AKIAREAL",
        s3_secret_access_key="realsecret",
        **overrides,
    )


def test_startup_config_validation_passes_in_dev_with_defaults() -> None:
    # Insecure defaults are tolerated outside prod (local dev/test).
    settings = _settings(app_env="dev")
    assert collect_critical_config_problems(settings) == []
    validate_critical_config(settings)  # must not raise


def test_startup_config_validation_fails_fast_with_insecure_defaults() -> None:
    settings = _settings()
    with pytest.raises(ConfigValidationError) as excinfo:
        validate_critical_config(settings)

    message = str(excinfo.value)
    # Every insecure default must be named so operators fix them in one pass.
    assert "jwt_secret" in message
    assert "postgres_dsn" in message
    assert "rabbitmq_url" in message
    assert "minioadmin" in message
    assert "bale_bot_token" in message


def test_config_validation_reports_all_five_default_problems() -> None:
    problems = collect_critical_config_problems(_settings())
    # jwt, bale token, postgres, rabbitmq, s3 (zarinpal skipped: sandbox on).
    assert len(problems) == 5


def test_config_validation_passes_with_secure_prod_values() -> None:
    settings = _secure_prod()
    assert collect_critical_config_problems(settings) == []
    validate_critical_config(settings)  # must not raise


def test_zarinpal_merchant_required_only_when_not_sandbox() -> None:
    # Sandbox on + empty merchant → acceptable.
    sandbox = _secure_prod(zarinpal_sandbox=True, zarinpal_merchant_id="")
    assert collect_critical_config_problems(sandbox) == []

    # Live gateway + empty merchant → hard failure.
    live = _secure_prod(zarinpal_sandbox=False, zarinpal_merchant_id="")
    problems = collect_critical_config_problems(live)
    assert any("zarinpal_merchant_id" in p for p in problems)

    # Live gateway + configured merchant → acceptable.
    live_ok = _secure_prod(zarinpal_sandbox=False, zarinpal_merchant_id="real-merchant")
    assert collect_critical_config_problems(live_ok) == []
