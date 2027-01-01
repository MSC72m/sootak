"""Forwarding tests for QueuePublisher adapter methods.

The six ``publish_adapter_*`` methods share a ParamSpec ``_publish_message``
helper; these tests exercise the real builder forwarding (task name, queue
name, envelope type/payload) with ``_publish`` captured, guarding against
builder/task-name mismatches that would publish under the wrong task.
"""

from typing import Any

import pytest

from sootak.common.config import get_settings
from sootak.modules.clients.base.contracts import RequestStage
from sootak.platform.queue.contracts import MessageEnvelope, MessageType
from sootak.platform.queue.publisher import QueuePublisher


class _Capture:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any]] = []

    async def __call__(self, task_name: str, queue_name: str, message: Any) -> None:
        self.calls.append((task_name, queue_name, message))


@pytest.fixture
def publisher_and_capture() -> tuple[QueuePublisher, _Capture]:
    publisher = QueuePublisher()
    capture = _Capture()
    publisher._publish = capture  # type: ignore[method-assign]
    return publisher, capture


def _assert_call(capture: _Capture, index: int, expected_type: MessageType, queue_attr: str) -> MessageEnvelope:
    task_name, queue_name, message = capture.calls[index]
    assert task_name == expected_type.value
    assert queue_name == getattr(get_settings(), queue_attr)
    assert isinstance(message, MessageEnvelope)
    assert message.type == expected_type
    assert task_name == message.type.value
    return message


@pytest.mark.asyncio
async def test_publish_adapter_bale_orchestrate(
    publisher_and_capture: tuple[QueuePublisher, _Capture],
) -> None:
    publisher, capture = publisher_and_capture
    await publisher.publish_adapter_bale_orchestrate(
        transcription_id="tx1", chat_id="42", trace_id="tr1", force=True
    )
    envelope = _assert_call(capture, 0, MessageType.ADAPTER_BALE_ORCHESTRATE_V1, "queue_name_adapter_bale_orchestrate")
    assert envelope.payload["transcription_id"] == "tx1"
    assert envelope.payload["force"] is True


@pytest.mark.asyncio
async def test_publish_adapter_telegram_orchestrate(
    publisher_and_capture: tuple[QueuePublisher, _Capture],
) -> None:
    publisher, capture = publisher_and_capture
    await publisher.publish_adapter_telegram_orchestrate(
        transcription_id="tx2", chat_id="43", trace_id="tr2"
    )
    envelope = _assert_call(capture, 0, MessageType.ADAPTER_TELEGRAM_ORCHESTRATE_V1, "queue_name_adapter_telegram_orchestrate")
    assert envelope.payload["transcription_id"] == "tx2"
    assert envelope.payload["force"] is False


@pytest.mark.asyncio
async def test_publish_adapter_bale_delivery(
    publisher_and_capture: tuple[QueuePublisher, _Capture],
) -> None:
    publisher, capture = publisher_and_capture
    await publisher.publish_adapter_bale_delivery(
        transcription_id="tx3",
        chat_id="44",
        stage=RequestStage.PROCESSING,
        progress_percentage=50,
        chunk_total=4,
        chunk_done=2,
        chunk_failed=0,
        partial_preview="hello",
        updated_at_iso="2027-01-01T00:00:00+00:00",
        trace_id="tr3",
    )
    envelope = _assert_call(capture, 0, MessageType.ADAPTER_BALE_DELIVERY_V1, "queue_name_adapter_bale_delivery")
    assert envelope.payload["progress_percentage"] == 50
    assert envelope.payload["partial_preview"] == "hello"


@pytest.mark.asyncio
async def test_publish_adapter_telegram_delivery(
    publisher_and_capture: tuple[QueuePublisher, _Capture],
) -> None:
    publisher, capture = publisher_and_capture
    await publisher.publish_adapter_telegram_delivery(
        transcription_id="tx4",
        chat_id="45",
        stage=RequestStage.COMPLETED,
        progress_percentage=100,
        chunk_total=1,
        chunk_done=1,
        chunk_failed=0,
        partial_preview=None,
        updated_at_iso="2027-01-01T00:00:00+00:00",
        trace_id="tr4",
        force=True,
    )
    envelope = _assert_call(capture, 0, MessageType.ADAPTER_TELEGRAM_DELIVERY_V1, "queue_name_adapter_telegram_delivery")
    assert envelope.payload["force"] is True


@pytest.mark.asyncio
async def test_publish_adapter_bale_media_ingest(
    publisher_and_capture: tuple[QueuePublisher, _Capture],
) -> None:
    publisher, capture = publisher_and_capture
    await publisher.publish_adapter_bale_media_ingest(
        chat_id="46", file_id="f1", filename="a.ogg", file_size_bytes=123, trace_id="tr5"
    )
    envelope = _assert_call(capture, 0, MessageType.ADAPTER_BALE_MEDIA_INGEST_V1, "queue_name_adapter_bale_media_ingest")
    assert envelope.payload["file_id"] == "f1"
    assert envelope.payload["file_size_bytes"] == 123


@pytest.mark.asyncio
async def test_publish_adapter_telegram_media_ingest(
    publisher_and_capture: tuple[QueuePublisher, _Capture],
) -> None:
    publisher, capture = publisher_and_capture
    await publisher.publish_adapter_telegram_media_ingest(
        chat_id="47", file_id="f2", filename="b.ogg", file_size_bytes=456, trace_id="tr6"
    )
    envelope = _assert_call(capture, 0, MessageType.ADAPTER_TELEGRAM_MEDIA_INGEST_V1, "queue_name_adapter_telegram_media_ingest")
    assert envelope.payload["file_id"] == "f2"
