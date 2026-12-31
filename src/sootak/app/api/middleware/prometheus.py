"""HTTP instrumentation middleware feeding the Prometheus registry."""

from __future__ import annotations

import time
from typing import cast

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from sootak.modules.metrics.prometheus import HTTP_DURATION, HTTP_REQUESTS


class PrometheusMiddleware(BaseHTTPMiddleware):
    """Records request count + duration per route template and status class."""

    async def dispatch(self, request: Request, call_next) -> Response:
        start = time.perf_counter()
        status_code = 500
        try:
            response = cast(Response, await call_next(request))
            status_code = response.status_code
            return response
        finally:
            duration = time.perf_counter() - start
            route = request.scope.get("route")
            path = getattr(route, "path", None) or request.url.path
            labels: dict[str, str] = {
                "method": request.method,
                "path": path,
                "status": f"{status_code // 100}xx",
            }
            HTTP_REQUESTS.inc(1.0, **labels)
            HTTP_DURATION.observe(duration, **labels)
