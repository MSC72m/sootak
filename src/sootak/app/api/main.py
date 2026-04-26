import asyncio
from contextlib import asynccontextmanager
import logging

from fastapi import FastAPI

from sootak.app.api.dependencies import get_db_metrics_store
from sootak.app.api.error_handlers import register_error_handlers
from sootak.app.api.routers.admin import router as admin_router
from sootak.app.api.routers.health import router as health_router
from sootak.app.api.routers.miniapp import router as miniapp_router
from sootak.app.api.routers.transcriptions import router as transcriptions_router
from sootak.app.api.routers.uploads import router as uploads_router
from sootak.app.bootstrap.db import init_database
from sootak.common.config import get_settings
from sootak.platform.container.providers import get_bale_backend_http_client
from sootak.platform.db.session import engine
from sootak.platform.queue.broker import broker
from sootak.platform.storage.bootstrap import ensure_bucket_exists
from sootak.platform.storage.s3 import S3Storage


settings = get_settings()
metrics_store = get_db_metrics_store()
logger = logging.getLogger(__name__)


async def _startup_broker_with_retry(*, attempts: int = 12, base_delay_sec: float = 1.0) -> None:
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            await broker.startup()
            return
        except RuntimeError as exc:
            last_error = exc
            if attempt == attempts:
                break
            await asyncio.sleep(base_delay_sec * attempt)
    if last_error is not None:
        raise last_error
    raise RuntimeError("broker startup failed without error context")


@asynccontextmanager
async def lifespan(_: FastAPI):
    await init_database(engine)
    if settings.s3_bootstrap_bucket_on_startup:
        logger.info("ensuring storage bucket exists", extra={"bucket": settings.s3_bucket_name})
        await ensure_bucket_exists(storage=S3Storage())
    await metrics_store.start()
    await _startup_broker_with_retry()
    try:
        yield
    finally:
        await get_bale_backend_http_client().aclose()
        await broker.shutdown()
        await metrics_store.shutdown()

app = FastAPI(
    title="Sootak API",
    debug=settings.app_debug,
    lifespan=lifespan,
)

register_error_handlers(app)

app.include_router(health_router)
app.include_router(miniapp_router)
app.include_router(admin_router, prefix=settings.api_v1_prefix)
app.include_router(transcriptions_router, prefix=settings.api_v1_prefix)
app.include_router(uploads_router, prefix=settings.api_v1_prefix)
