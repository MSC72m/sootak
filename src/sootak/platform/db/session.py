from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from sootak.common.config import get_settings


settings = get_settings()
engine = create_async_engine(settings.postgres_dsn, future=True)
SessionFactory = async_sessionmaker(engine, expire_on_commit=False)


async def _session() -> AsyncGenerator[AsyncSession, None]:
    async with SessionFactory() as session:
        yield session


async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    async for session in _session():
        yield session


async def get_async_session() -> AsyncGenerator[AsyncSession, None]:
    """Compatibility dependency for worker modules that use TaskiqDepends."""
    async for session in _session():
        yield session
