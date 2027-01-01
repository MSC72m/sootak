"""Centralized logging configuration (called once per process entrypoint).

Without this, Python's default root level (WARNING) silently drops most
application INFO logs in production. ``configure_logging`` installs a single
stdout handler: human-readable text in dev, one-JSON-object-per-line in prod
(or whenever ``LOG_FORMAT=json``), preserving the structured ``extra={}``
fields the codebase already emits (trace_id, chat_id, transcription_id, ...).
"""

from __future__ import annotations

from datetime import UTC, datetime
import json
import logging
import sys
from typing import Any


_STANDARD_RECORD_ATTRS = frozenset(
    {
        "name", "msg", "args", "levelname", "levelno", "pathname", "filename",
        "module", "exc_info", "exc_text", "stack_info", "lineno", "funcName",
        "created", "msecs", "relativeCreated", "thread", "threadName",
        "processName", "process", "message", "asctime", "taskName",
    }
)

_configured = False


class JsonFormatter(logging.Formatter):
    """Render each record as a single JSON object on one line."""

    def format(self, record: logging.LogRecord) -> str:
        from sootak.common.tracing import current_trace_id

        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        payload.update(
            {
                key: value
                for key, value in record.__dict__.items()
                if key not in _STANDARD_RECORD_ATTRS and not key.startswith("_")
            }
        )
        trace_id = current_trace_id.get()
        if trace_id and "trace_id" not in payload:
            payload["trace_id"] = trace_id
        if record.exc_info and record.exc_info[0] is not None:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging() -> None:
    """Configure root logging from settings (idempotent per process)."""
    global _configured
    if _configured:
        return
    _configured = True

    from sootak.common.config import get_settings

    settings = get_settings()
    level = getattr(logging, str(settings.log_level).upper(), logging.INFO)
    use_json = settings.log_format == "json" or (
        settings.log_format == "text" and settings.app_env == "prod"
    )

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        JsonFormatter()
        if use_json
        else logging.Formatter("%(asctime)s | %(levelname)-8s | %(name)s | %(message)s")
    )
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)
    for noisy in ("uvicorn", "uvicorn.error", "uvicorn.access", "taskiq"):
        logging.getLogger(noisy).setLevel(level)
