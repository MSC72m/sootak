import asyncio
from contextlib import asynccontextmanager
import logging
import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from sootak.app.api.dependencies import get_db_metrics_store
from sootak.app.api.error_handlers import register_error_handlers
from sootak.app.api.routers.admin import router as admin_router
from sootak.app.api.routers.bale_payment import router as bale_payment_router
from sootak.app.api.routers.health import router as health_router
from sootak.app.api.routers.miniapp import router as miniapp_router
from sootak.app.api.routers.miniapp_auth import router as miniapp_auth_router
from sootak.app.api.routers.miniapp_billing import router as miniapp_billing_router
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

# Check if we're in test mode
IS_TEST_MODE = os.getenv("PYTEST_CURRENT_TEST") is not None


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
    if settings.s3_bootstrap_bucket_on_startup and not IS_TEST_MODE:
        logger.info("ensuring storage bucket exists", extra={"bucket": settings.s3_bucket_name})
        await ensure_bucket_exists(storage=S3Storage())
    
    # Skip metrics and broker startup in test mode
    if not IS_TEST_MODE:
        await metrics_store.start()
        await _startup_broker_with_retry()
    
    try:
        yield
    finally:
        if not IS_TEST_MODE:
            await get_bale_backend_http_client().aclose()
            await broker.shutdown()
            await metrics_store.shutdown()

app = FastAPI(
    title="Sootak API",
    debug=settings.app_debug,
    lifespan=lifespan,
)


class BaleCSPMiddleware(BaseHTTPMiddleware):
    """Middleware to add CSP headers for Bale miniapp compatibility."""
    
    async def dispatch(self, request: Request, call_next):
        response: Response = await call_next(request)
        
        # Add CSP header to allow embedding in Bale
        # This allows the miniapp to be loaded in an iframe from Bale domains
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline' 'unsafe-eval' https://web.bale.ai; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: https:; "
            "font-src 'self' data:; "
            "connect-src 'self' https://tapi.bale.ai; "
            "frame-src https://*.bale.ai; "
            "frame-ancestors https://*.bale.ai"
        )
        
        # Ensure X-Frame-Options is NOT set (it would block iframe embedding)
        # Remove it if it was set by any other middleware
        response.headers.pop("X-Frame-Options", None)
        
        return response


app.add_middleware(BaleCSPMiddleware)

register_error_handlers(app)

app.include_router(health_router)
app.include_router(miniapp_router)
app.include_router(miniapp_auth_router, prefix=settings.api_v1_prefix)
app.include_router(miniapp_billing_router, prefix=settings.api_v1_prefix)
app.include_router(bale_payment_router, prefix=settings.api_v1_prefix)
app.include_router(admin_router, prefix=settings.api_v1_prefix)
app.include_router(transcriptions_router, prefix=settings.api_v1_prefix)
app.include_router(uploads_router, prefix=settings.api_v1_prefix)

# Mount static files for frontend
static_dir = Path(__file__).parent / "static"
if static_dir.exists():
    app.mount("/", StaticFiles(directory=str(static_dir), html=True), name="static")
