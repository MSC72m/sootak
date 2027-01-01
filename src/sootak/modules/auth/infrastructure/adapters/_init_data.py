"""Shared WebAppData InitData-validation helpers for the Bale/Telegram adapters.

Both platforms use the same HMAC-SHA256 ``WebAppData`` scheme, so signature
checking, user extraction, and the validation driver live here (private to
the adapters package). Platform-specific semantics stay in each adapter:
``_auth_date_or_error`` (Bale: optional/far-future accepted; Telegram:
required/future-skew rejected) and ``validate_webhook`` are NOT shared.

Log lines carry a platform label (``""`` for Bale, ``"Telegram "`` for
Telegram) passed via the ``platform`` argument, and each adapter passes its
own module ``logger`` so log record names are unchanged. All returned
``error_message`` strings are platform-neutral and identical to the
pre-dedupe models.
"""

from collections.abc import Callable
import hashlib
import hmac
import json
import logging
from urllib.parse import parse_qs, unquote

from sootak.modules.auth.domain.ports import CredentialValidationResult


def invalid(message: str) -> CredentialValidationResult:
    return CredentialValidationResult(
        valid=False,
        provider_user_id=None,
        user_data=None,
        error_message=message,
    )


def _label(platform: str) -> str:
    return "Telegram " if platform == "telegram" else ""


def signature_error(
    parsed: dict, bot_token: str, *, platform: str, logger: logging.Logger
) -> CredentialValidationResult | None:
    """Validate the HMAC signature; ``None`` means the signature is valid."""
    label = _label(platform)
    received_hash = parsed.get("hash", [None])[0]
    if not received_hash:
        logger.warning(f"Missing hash in {label}InitData")
        return invalid("Missing hash in InitData")
    data_check_items = []
    for key, values in sorted(parsed.items()):
        if key != "hash":
            value = values[0] if values else ""
            data_check_items.append(f"{key}={value}")
    data_check_string = "\n".join(data_check_items)
    secret_key = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    expected_hash = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(received_hash, expected_hash):
        logger.warning(f"Invalid {label}InitData hash")
        return invalid("Invalid InitData signature")
    return None


def user_result(
    parsed: dict, auth_date: int | None, *, platform: str, logger: logging.Logger
) -> CredentialValidationResult:
    """Build the success result from the ``user`` payload (or an error result)."""
    label = _label(platform)
    user_json = parsed.get("user", [None])[0]
    if not user_json:
        logger.warning(f"Missing user in {label}InitData")
        return invalid("Missing user data in InitData")
    user_data = json.loads(unquote(user_json))
    raw_user_id = user_data.get("id") if isinstance(user_data, dict) else None
    if raw_user_id is None or str(raw_user_id) in ("", "None"):
        logger.warning(f"Missing user ID in {label}InitData")
        return invalid("Missing user ID in InitData")
    provider_user_id = str(raw_user_id)
    user_data["auth_date"] = auth_date
    user_data["query_id"] = parsed.get("query_id", [None])[0]
    user_data["start_param"] = parsed.get("start_param", [None])[0]
    logger.info(f"{label}InitData validated successfully: user_id={provider_user_id}")
    return CredentialValidationResult(
        valid=True,
        provider_user_id=provider_user_id,
        user_data=user_data,
        error_message=None,
    )


def run_validation(
    credentials: str,
    *,
    bot_token: str,
    platform: str,
    logger: logging.Logger,
    auth_date_or_error: Callable[[dict], int | None | CredentialValidationResult],
) -> CredentialValidationResult:
    """Parse → signature → auth_date (adapter-specific) → user, catch-all last."""
    label = _label(platform)
    try:
        parsed = parse_qs(credentials)
        if (error := signature_error(parsed, bot_token, platform=platform, logger=logger)) is not None:
            return error
        auth_date = auth_date_or_error(parsed)
        if isinstance(auth_date, CredentialValidationResult):
            return auth_date
        return user_result(parsed, auth_date, platform=platform, logger=logger)
    except Exception as exc:
        logger.error(f"Error validating {label}InitData: {exc}")
        return invalid(f"InitData validation error: {exc!s}")
