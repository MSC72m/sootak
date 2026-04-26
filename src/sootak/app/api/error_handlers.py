import logging

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from sootak.common.errors import SootakError
from sootak.common.ids import new_id


logger = logging.getLogger(__name__)


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(RequestValidationError)
    async def handle_request_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        trace_id = request.headers.get("X-Trace-Id") or new_id("trc")
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "VALIDATION_ERROR",
                    "message": "request validation failed",
                    "details": {"fields": exc.errors()},
                },
                "trace_id": trace_id,
            },
        )

    @app.exception_handler(HTTPException)
    async def handle_http_exception(request: Request, exc: HTTPException) -> JSONResponse:
        trace_id = request.headers.get("X-Trace-Id") or new_id("trc")
        detail = exc.detail if isinstance(exc.detail, str) else "http error"
        if exc.status_code in {401, 403}:
            details = {"auth": "authentication required"}
        elif exc.status_code == 404:
            details = {"resource": "not found"}
        else:
            details = {}
        status_to_code = {
            400: "VALIDATION_ERROR",
            401: "UNAUTHORIZED",
            403: "FORBIDDEN",
            404: "NOT_FOUND",
            409: "CONFLICT",
            500: "INTERNAL_ERROR",
        }
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": status_to_code.get(exc.status_code, "HTTP_ERROR"),
                    "message": detail,
                    "details": details,
                },
                "trace_id": trace_id,
            },
        )

    @app.exception_handler(SootakError)
    async def handle_sootak_error(request: Request, exc: SootakError) -> JSONResponse:
        trace_id = request.headers.get("X-Trace-Id") or new_id("trc")
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "details": {},
                },
                "trace_id": trace_id,
            },
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        trace_id = request.headers.get("X-Trace-Id") or new_id("trc")
        logger.exception("unhandled request error", extra={"trace_id": trace_id}, exc_info=exc)
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "INTERNAL_ERROR",
                    "message": "internal server error",
                    "details": {},
                },
                "trace_id": trace_id,
            },
        )
