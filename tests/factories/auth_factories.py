"""Test data factories for authentication.

This module provides factory functions for creating test data
related to authentication, including Bale InitData with valid
and invalid HMAC signatures.
"""

from datetime import UTC, datetime
from datetime import timedelta
import hashlib
import hmac
import json
from typing import Any
from urllib.parse import urlencode


def create_valid_bale_init_data(
    bot_token: str,
    user_id: int = 12345,
    first_name: str = "Test",
    last_name: str | None = "User",
    username: str | None = "testuser",
    language_code: str = "fa",
    auth_date: int | None = None,
    auth_date_offset: int | None = None,
    query_id: str | None = None,
    start_param: str | None = None,
) -> str:
    """Create valid Bale InitData with correct HMAC signature.

    This factory creates InitData that will pass HMAC-SHA256 validation,
    following Bale's authentication protocol.

    Args:
        bot_token: Bale bot token for signature generation
        user_id: User ID
        first_name: User's first name
        last_name: User's last name (optional)
        username: User's username (optional)
        language_code: User's language code
        auth_date: Authentication timestamp (defaults to current time)
        query_id: Query ID (optional)
        start_param: Start parameter for deep linking (optional)

    Returns:
        InitData string with valid HMAC signature
    """
    if auth_date is None and auth_date_offset is not None:
        auth_date = int((datetime.now(UTC) + timedelta(seconds=auth_date_offset)).timestamp())
    elif auth_date is None:
        auth_date = int(datetime.now(UTC).timestamp())

    # Create user data
    user_data = {
        "id": user_id,
        "first_name": first_name,
        "language_code": language_code,
    }

    if last_name:
        user_data["last_name"] = last_name
    if username:
        user_data["username"] = username

    # Create data dict
    data = {
        "user": json.dumps(user_data, separators=(",", ":")),
        "auth_date": str(auth_date),
    }

    if query_id:
        data["query_id"] = query_id
    if start_param:
        data["start_param"] = start_param

    # Create data_check_string (sorted alphabetically)
    data_check_items = []
    for key in sorted(data.keys()):
        data_check_items.append(f"{key}={data[key]}")
    data_check_string = "\n".join(data_check_items)

    # Calculate secret key
    secret_key = hmac.new(
        b"WebAppData",
        bot_token.encode(),
        hashlib.sha256,
    ).digest()

    # Calculate hash
    hash_value = hmac.new(
        secret_key,
        data_check_string.encode(),
        hashlib.sha256,
    ).hexdigest()

    # Add hash to data
    data["hash"] = hash_value

    # Return as query string
    return urlencode(data)


def create_invalid_bale_init_data(
    user_id: int = 12345,
    first_name: str = "Test",
    last_name: str | None = "User",
    username: str | None = "testuser",
    language_code: str = "fa",
    auth_date: int | None = None,
) -> str:
    """Create invalid Bale InitData with incorrect HMAC signature.

    This factory creates InitData that will fail HMAC-SHA256 validation.

    Args:
        user_id: User ID
        first_name: User's first name
        last_name: User's last name (optional)
        username: User's username (optional)
        language_code: User's language code
        auth_date: Authentication timestamp (defaults to current time)

    Returns:
        InitData string with invalid HMAC signature
    """
    if auth_date is None:
        auth_date = int(datetime.now(UTC).timestamp())

    # Create user data
    user_data = {
        "id": user_id,
        "first_name": first_name,
        "language_code": language_code,
    }

    if last_name:
        user_data["last_name"] = last_name
    if username:
        user_data["username"] = username

    # Create data dict with invalid hash
    data = {
        "user": json.dumps(user_data, separators=(",", ":")),
        "auth_date": str(auth_date),
        "hash": "invalid_hash_value_that_will_fail_verification",
    }

    # Return as query string
    return urlencode(data)


def create_expired_bale_init_data(
    bot_token: str,
    user_id: int = 12345,
    first_name: str = "Test",
    age_seconds: int = 7200,  # 2 hours old
) -> str:
    """Create expired Bale InitData with valid signature but old timestamp.

    This factory creates InitData that will pass signature validation
    but fail timestamp validation.

    Args:
        bot_token: Bale bot token for signature generation
        user_id: User ID
        first_name: User's first name
        age_seconds: How old the InitData should be in seconds

    Returns:
        InitData string with valid signature but expired timestamp
    """
    # Create old timestamp
    auth_date = int(datetime.now(UTC).timestamp()) - age_seconds

    return create_valid_bale_init_data(
        bot_token=bot_token,
        user_id=user_id,
        first_name=first_name,
        auth_date=auth_date,
    )


def create_init_data_missing_hash(
    user_id: int = 12345,
    first_name: str = "Test",
) -> str:
    """Create Bale InitData without hash parameter.

    This factory creates InitData that is missing the required hash parameter.

    Args:
        user_id: User ID
        first_name: User's first name

    Returns:
        InitData string without hash parameter
    """
    user_data = {
        "id": user_id,
        "first_name": first_name,
        "language_code": "fa",
    }

    data = {
        "user": json.dumps(user_data, separators=(",", ":")),
        "auth_date": str(int(datetime.now(UTC).timestamp())),
    }

    return urlencode(data)


def create_init_data_missing_user(
    bot_token: str,
) -> str:
    """Create Bale InitData without user data.

    This factory creates InitData that is missing the required user parameter.

    Args:
        bot_token: Bale bot token for signature generation

    Returns:
        InitData string without user parameter
    """
    auth_date = int(datetime.now(UTC).timestamp())

    data = {
        "auth_date": str(auth_date),
    }

    # Create data_check_string
    data_check_string = f"auth_date={auth_date}"

    # Calculate secret key and hash
    secret_key = hmac.new(
        b"WebAppData",
        bot_token.encode(),
        hashlib.sha256,
    ).digest()

    hash_value = hmac.new(
        secret_key,
        data_check_string.encode(),
        hashlib.sha256,
    ).hexdigest()

    data["hash"] = hash_value

    return urlencode(data)


def create_test_user_data(
    user_id: int = 12345,
    first_name: str = "Test",
    last_name: str | None = "User",
    username: str | None = "testuser",
    language_code: str = "fa",
) -> dict[str, Any]:
    """Create test user data dictionary.

    Args:
        user_id: User ID
        first_name: User's first name
        last_name: User's last name (optional)
        username: User's username (optional)
        language_code: User's language code

    Returns:
        User data dictionary
    """
    user_data = {
        "id": user_id,
        "first_name": first_name,
        "language_code": language_code,
    }

    if last_name:
        user_data["last_name"] = last_name
    if username:
        user_data["username"] = username

    return user_data
