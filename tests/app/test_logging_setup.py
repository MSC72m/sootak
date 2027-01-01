"""JSON log formatter: one object per line, structured extras preserved."""

import json
import logging

from sootak.common.logging_setup import JsonFormatter


def _record(message: str = "hello %s") -> logging.LogRecord:
    return logging.LogRecord(
        "sootak.test", logging.INFO, __file__, 42, message, ("world",), None
    )


def test_json_formatter_includes_core_fields_and_extras() -> None:
    record = _record()
    record.trace_id = "trc-123"  # type: ignore[attr-defined]
    record.chat_id = "42"  # type: ignore[attr-defined]

    payload = json.loads(JsonFormatter().format(record))

    assert payload["level"] == "INFO"
    assert payload["logger"] == "sootak.test"
    assert payload["msg"] == "hello world"
    assert payload["trace_id"] == "trc-123"
    assert payload["chat_id"] == "42"
    assert payload["ts"].endswith("+00:00")


def test_json_formatter_includes_exception() -> None:
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        record = logging.LogRecord(
            "sootak.test", logging.ERROR, __file__, 1, "failed", (), None
        )
        import sys

        record.exc_info = sys.exc_info()

    payload = json.loads(JsonFormatter().format(record))
    assert payload["level"] == "ERROR"
    assert "RuntimeError: boom" in payload["exception"]
