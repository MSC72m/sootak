from contextlib import asynccontextmanager

from fastapi import FastAPI

from sootak.app.api.error_handlers import register_error_handlers
from sootak.app.api.routers.health import router as health_router
from sootak.app.api.routers.transcriptions import router as transcriptions_router
from sootak.app.api.routers.uploads import router as uploads_router
from sootak.app.bootstrap.db import init_database
from sootak.common.config import get_settings
from sootak.platform.db.session import engine
from sootak.platform.queue.broker import broker


settings = get_settings()


@asynccontextmanager
async def lifespan(_: FastAPI):
    await init_database(engine)
    await broker.startup()
    try:
        yield
    finally:
        await broker.shutdown()

app = FastAPI(
    title="Sootak API",
    debug=settings.app_debug,
    lifespan=lifespan,
)

register_error_handlers(app)

app.include_router(health_router)
app.include_router(transcriptions_router, prefix=settings.api_v1_prefix)
app.include_router(uploads_router, prefix=settings.api_v1_prefix)
