from sqlalchemy.ext.asyncio import AsyncEngine

from sootak.platform.db.base import Base


async def init_database(engine: AsyncEngine) -> None:
    import sootak.modules.transcription.infrastructure.models  # noqa: F401

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
