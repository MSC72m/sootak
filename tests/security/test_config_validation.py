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
        # Pinned so ambient environment variables can never mask (or satisfy)
        # the payment-credential checks regardless of test ordering.
        "zarinpal_callback_url": "",
        "bale_payment_provider_token": "",
        "postgres_dsn": "postgresql+asyncpg://postgres:postgres@localhost:5432/sootak",
        "rabbitmq_url": "amqp://admin:admin@localhost:5672/",
        "s3_access_key_id": "minioadmin",
        "s3_secret_access_key": "minioadmin",
        "internal_admin_secret": "",
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)


def _secure_prod(**overrides) -> Settings:
    base: dict = {
        "jwt_secret": "a-very-strong-random-secret-value",
        "bale_bot_token": "123:realtoken",
        "postgres_dsn": "postgresql+asyncpg://sootak:s3cret@db:5432/sootak",
        "rabbitmq_url": "amqp://sootak:s3cret@rabbit:5672/",
        "s3_access_key_id": "AKIAREAL",
        "s3_secret_access_key": "realsecret",
        "zarinpal_merchant_id": "real-merchant",
        "zarinpal_callback_url": "https://api.example.com/v1/bale/payment/callback",
        "bale_payment_provider_token": "real-provider-token",
        "internal_admin_secret": "a-very-strong-internal-admin-secret-value",
    }
    base.update(overrides)
    return _settings(**base)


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
    assert "internal_admin_secret" in message


def test_config_validation_reports_all_default_problems() -> None:
    problems = collect_critical_config_problems(_settings())
    joined = "\n".join(problems)
    for needle in (
        "jwt_secret",
        "bale_bot_token",
        "zarinpal_merchant_id",
        "zarinpal_callback_url",
        "bale_payment_provider_token",
        "postgres_dsn",
        "rabbitmq_url",
        "minioadmin",
        "internal_admin_secret",
    ):
        assert needle in joined, f"missing problem for {needle!r}: {problems}"


def test_config_validation_passes_with_secure_prod_values() -> None:
    settings = _secure_prod()
    assert collect_critical_config_problems(settings) == []
    validate_critical_config(settings)  # must not raise


def test_zarinpal_payment_credentials_required_even_in_sandbox() -> None:
    """Regression: an empty merchant id previously passed while sandbox was on,
    so a compose-based 'production' stack silently ran sandbox payments."""
    # Sandbox on + empty merchant → hard failure (was silently accepted).
    sandbox = _secure_prod(zarinpal_merchant_id="")
    problems = collect_critical_config_problems(sandbox)
    assert any("zarinpal_merchant_id" in p for p in problems)

    # Empty callback URL / provider token are likewise fatal in prod.
    assert any("zarinpal_callback_url" in p for p in collect_critical_config_problems(
        _secure_prod(zarinpal_callback_url="")
    ))
    assert any("bale_payment_provider_token" in p for p in collect_critical_config_problems(
        _secure_prod(bale_payment_provider_token="")
    ))


def test_internal_admin_secret_required_in_prod() -> None:
    """Empty/weak INTERNAL_ADMIN_SECRET is fatal in prod (admin fails closed)."""
    for weak in ("", "   ", "short", "change-me-in-production"):
        problems = collect_critical_config_problems(_secure_prod(internal_admin_secret=weak))
        assert any("internal_admin_secret" in p for p in problems), weak

    # A strong secret clears the check, and dev tolerates an unset one.
    assert collect_critical_config_problems(_secure_prod()) == []
    assert collect_critical_config_problems(_settings(app_env="dev")) == []
