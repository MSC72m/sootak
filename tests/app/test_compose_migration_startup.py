"""Regression coverage for multi-head Alembic startup in Compose."""

from pathlib import Path

import pytest


@pytest.mark.unit
def test_compose_api_startup_upgrades_all_alembic_heads() -> None:
    root = Path(__file__).resolve().parents[2]
    for filename in ("docker-compose.yml", "docker-compose.deploy.yml"):
        content = (root / filename).read_text(encoding="utf-8")
        assert "alembic upgrade heads" in content
        assert "alembic upgrade head &&" not in content
        # Native development may use localhost, but Compose services must use
        # the Docker-network hostname and never inherit a host-local override.
        assert "REDIS_HOST: redis" in content
        assert "REDIS_HOST: ${REDIS_HOST:-redis}" not in content
