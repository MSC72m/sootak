from fastapi import FastAPI

from sootak.app.api.routers.health import router as health_router
from sootak.app.api.routers.transcriptions import router as transcriptions_router
from sootak.app.bootstrap.db import init_database
from sootak.common.config import get_settings
from sootak.platform.db.session import engine
from sootak.platform.queue.broker import broker


settings = get_settings()

app = FastAPI(
    title="Sootak API",
    debug=settings.app_debug,
)

app.include_router(health_router)
app.include_router(transcriptions_router, prefix=settings.api_v1_prefix)


@app.on_event("startup")
async def startup() -> None:
    await init_database(engine)
    await broker.startup()


@app.on_event("shutdown")
async def shutdown() -> None:
    await broker.shutdown()
