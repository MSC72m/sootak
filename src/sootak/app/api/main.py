import asyncio
from contextlib import asynccontextmanager
import logging
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from sootak.app.api.dependencies import get_db_metrics_store
from sootak.app.api.error_handlers import register_error_handlers
from sootak.app.api.middleware.prometheus import PrometheusMiddleware
from sootak.app.api.routers.admin import router as admin_router
from sootak.app.api.routers.bale_payment import router as bale_payment_router
from sootak.app.api.routers.health import router as health_router
from sootak.app.api.routers.internal_auth import router as internal_auth_router
from sootak.app.api.routers.metrics import router as metrics_router
from sootak.app.api.routers.miniapp_auth import router as miniapp_auth_router
from sootak.app.api.routers.miniapp_billing import router as miniapp_billing_router
from sootak.app.api.routers.miniapp_transcriptions import router as miniapp_transcriptions_router
from sootak.app.api.routers.transcriptions import router as transcriptions_router
from sootak.app.api.routers.uploads import router as uploads_router
from sootak.app.bootstrap.db import init_database
from sootak.app.bootstrap.providers import get_bale_backend_http_client
from sootak.common.config import get_settings, validate_critical_config
from sootak.common.logging_setup import configure_logging
from sootak.common.tracing import TracingMiddleware, configure_tracing
from sootak.platform.asr.dependencies import validate_asr_runtime_dependencies
from sootak.platform.db.session import engine
from sootak.platform.queue.broker import broker
from sootak.platform.storage.s3 import S3Storage


settings = get_settings()
configure_logging()
configure_tracing("sootak-api")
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
    # Fail fast on missing/insecure critical config before serving traffic
    # (Req 11.1). A no-op unless app_env=prod with insecure defaults.
    validate_critical_config(settings)
    validate_asr_runtime_dependencies(settings)

    await init_database(engine)
    if settings.s3_bootstrap_bucket_on_startup and not IS_TEST_MODE:
        logger.info("ensuring storage bucket exists", extra={"bucket": settings.s3_bucket_name})
        await S3Storage().ensure_bucket_exists()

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


class MiniAppCSPMiddleware(BaseHTTPMiddleware):
    """Middleware to add CSP headers for Bale miniapp compatibility.

    ACCEPTED RISK (audit D4): the ``script-src`` directive includes
    ``'unsafe-inline'`` and ``'unsafe-eval'``, and ``style-src`` includes
    ``'unsafe-inline'``. These weaken the XSS posture but are **required by the
    Bale WebView**: the Bale in-app browser injects inline bootstrap scripts and
    the mini-app's bundler/runtime relies on inline styles and ``eval``-based
    evaluation, so tightening these directives currently breaks the mini-app.

    Scope is deliberately constrained to limit blast radius:
    * scripts/connect are pinned to ``'self'`` plus the Bale/Telegram SDK
      origins (``web.bale.ai`` / ``tapi.bale.ai`` / ``telegram.org``);
    * framing is restricted to ``*.bale.ai`` and ``*.telegram.org`` via
      ``frame-src`` / ``frame-ancestors`` (the mini-app is only ever
      embedded by Bale or Telegram).

    Revisit once Bale supports nonce/hash-based CSP or the front-end ships a
    build with no inline scripts/eval, at which point ``'unsafe-inline'`` /
    ``'unsafe-eval'`` should be dropped. Tracked in
    ``docs/archive/release/launch-checklist-v1.md`` §1.
    """

    async def dispatch(self, request: Request, call_next):
        response: Response = await call_next(request)

        # Add CSP header to allow embedding in Bale
        # This allows the miniapp to be loaded in an iframe from Bale domains.
        # NOTE: 'unsafe-inline'/'unsafe-eval' below are an accepted risk required
        # by the Bale WebView — see the class docstring and launch checklist §1.
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline' 'unsafe-eval' https://web.bale.ai https://tapi.bale.ai https://telegram.org; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: https:; "
            "font-src 'self' data:; "
            "connect-src 'self' https://tapi.bale.ai; "
            "frame-src https://*.bale.ai https://*.telegram.org; "
            "frame-ancestors https://*.bale.ai https://*.telegram.org"
        )

        # Ensure X-Frame-Options is NOT set (it would block iframe embedding)
        # Remove it if it was set by any other middleware
        if "X-Frame-Options" in response.headers:
            del response.headers["X-Frame-Options"]

        return response


app.add_middleware(TracingMiddleware)
app.add_middleware(MiniAppCSPMiddleware)
app.add_middleware(PrometheusMiddleware)

# Backwards-compatible alias (pre-dual-platform name).
BaleCSPMiddleware = MiniAppCSPMiddleware

register_error_handlers(app)

app.include_router(health_router)
app.include_router(metrics_router)
app.include_router(internal_auth_router, prefix=settings.api_v1_prefix)
app.include_router(miniapp_auth_router, prefix=settings.api_v1_prefix)
app.include_router(miniapp_billing_router, prefix=settings.api_v1_prefix)
app.include_router(miniapp_transcriptions_router, prefix=settings.api_v1_prefix)
app.include_router(bale_payment_router, prefix=settings.api_v1_prefix)
app.include_router(admin_router, prefix=settings.api_v1_prefix)
app.include_router(transcriptions_router, prefix=settings.api_v1_prefix)
app.include_router(uploads_router, prefix=settings.api_v1_prefix)

# --------------------------------------------------------------------------- #
# MiniApp static serving (built frontend copied to app/static by the image).
# The SPA is mounted under /miniapp; unknown subpaths fall back to index.html
# (client-side routing), real files are served directly. Path traversal
# outside the static dir is rejected by resolving and prefix-checking.
# --------------------------------------------------------------------------- #
_STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


@app.get("/miniapp", include_in_schema=False)
@app.get("/miniapp/{path:path}", include_in_schema=False)
async def serve_miniapp(path: str = "") -> FileResponse:
    index = _STATIC_DIR / "index.html"
    if not index.is_file():
        raise HTTPException(status_code=404, detail="miniapp not built")
    if path:
        candidate = (_STATIC_DIR / path).resolve()
        if candidate.is_relative_to(_STATIC_DIR.resolve()) and candidate.is_file():
            return FileResponse(candidate)
    return FileResponse(index)
