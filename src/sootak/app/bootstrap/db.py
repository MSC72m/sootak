from sqlalchemy.ext.asyncio import AsyncEngine


async def init_database(engine: AsyncEngine) -> None:
    del engine
