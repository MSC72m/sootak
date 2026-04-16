from __future__ import annotations

import asyncio
import subprocess

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from sootak.common.config import get_settings


CORE_TABLES = {
    "users",
    "transcriptions",
    "idempotency_records",
    "transcription_events",
    "transcription_chunks",
}


async def _existing_tables(dsn: str) -> set[str]:
    engine = create_async_engine(dsn, future=True)
    try:
        async with engine.begin() as conn:
            rows = await conn.execute(
                text(
                    """
                    SELECT table_name
                    FROM information_schema.tables
                    WHERE table_schema = 'public'
                    """
                )
            )
            return {str(r[0]) for r in rows}
    finally:
        await engine.dispose()


def _run(cmd: list[str]) -> None:
    subprocess.run(cmd, check=True)


def main() -> None:
    settings = get_settings()
    tables = asyncio.run(_existing_tables(settings.postgres_dsn))

    if CORE_TABLES.intersection(tables) and "alembic_version" not in tables:
        _run(["alembic", "stamp", "0001_initial_schema"])

    _run(["alembic", "upgrade", "head"])


if __name__ == "__main__":
    main()
