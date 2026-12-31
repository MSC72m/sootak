"""Platform-bound queue publisher for adapter workers.

One publisher implementation parameterized by platform name. It delegates to
the platform-specific contract builders and queue names, and can adapt legacy
publisher objects exposing ``publish_adapter_{platform}_*`` methods (used by
existing tests/fakes and the main ``QueuePublisher``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from taskiq.kicker import AsyncKicker

from sootak.common.config import get_settings


if TYPE_CHECKING:
    from sootak.modules.clients.base.contracts import RequestStage
from sootak.platform.queue.broker import broker
from sootak.platform.queue.contracts import (
    MessageType,
    build_adapter_bale_delivery_message,
    build_adapter_bale_media_ingest_message,
    build_adapter_bale_orchestrate_message,
    build_adapter_telegram_delivery_message,
    build_adapter_telegram_media_ingest_message,
    build_adapter_telegram_orchestrate_message,
)


_BUILDERS = {
    "bale": (
        build_adapter_bale_orchestrate_message,
        build_adapter_bale_delivery_message,
        build_adapter_bale_media_ingest_message,
    ),
    "telegram": (
        build_adapter_telegram_orchestrate_message,
        build_adapter_telegram_delivery_message,
        build_adapter_telegram_media_ingest_message,
    ),
}

_MESSAGE_TYPES = {
    "bale": (
        MessageType.ADAPTER_BALE_ORCHESTRATE_V1,
        MessageType.ADAPTER_BALE_DELIVERY_V1,
        MessageType.ADAPTER_BALE_MEDIA_INGEST_V1,
    ),
    "telegram": (
        MessageType.ADAPTER_TELEGRAM_ORCHESTRATE_V1,
        MessageType.ADAPTER_TELEGRAM_DELIVERY_V1,
        MessageType.ADAPTER_TELEGRAM_MEDIA_INGEST_V1,
    ),
}


class PlatformQueuePublisher:
    """Publishes adapter queue messages for one platform."""

    def __init__(self, platform: str, *, legacy: Any | None = None) -> None:
        self._platform = platform
        self._settings = get_settings()
        self._legacy = legacy

    @classmethod
    def from_legacy(cls, platform: str, publisher: Any) -> PlatformQueuePublisher:
        """Wrap a publisher exposing ``publish_adapter_{platform}_*`` methods."""
        if isinstance(publisher, cls):
            return publisher
        return cls(platform, legacy=publisher)

    def _queue_name(self, kind: str) -> str:
        return str(getattr(self._settings, f"queue_name_adapter_{self._platform}_{kind}"))

    async def _delegate(self, method: str, **kwargs: Any) -> bool:
        if self._legacy is None:
            return False
        fn = getattr(self._legacy, f"publish_adapter_{self._platform}_{method}", None)
        if fn is None:
            fn = getattr(self._legacy, method, None)
        if fn is None:
            return False
        await fn(**kwargs)
        return True

    async def publish_orchestrate(
        self, *, transcription_id: str, chat_id: str, trace_id: str, force: bool = False
    ) -> None:
        if await self._delegate(
            "orchestrate",
            transcription_id=transcription_id,
            chat_id=chat_id,
            trace_id=trace_id,
            force=force,
        ):
            return
        builder = _BUILDERS[self._platform][0]
        message = builder(
            transcription_id=transcription_id, chat_id=chat_id, trace_id=trace_id, force=force
        )
        kicker: Any = AsyncKicker(
            task_name=_MESSAGE_TYPES[self._platform][0],
            broker=broker,
            labels={"queue_name": self._queue_name("orchestrate")},
        )
        await kicker.kiq(message.model_dump(mode="json"))

    async def publish_delivery(
        self,
        *,
        transcription_id: str,
        chat_id: str,
        stage: RequestStage,
        progress_percentage: int,
        chunk_total: int,
        chunk_done: int,
        chunk_failed: int,
        partial_preview: str | None,
        updated_at_iso: str,
        trace_id: str,
        force: bool = False,
    ) -> None:
        kwargs: dict[str, Any] = {
            "transcription_id": transcription_id,
            "chat_id": chat_id,
            "stage": stage,
            "progress_percentage": progress_percentage,
            "chunk_total": chunk_total,
            "chunk_done": chunk_done,
            "chunk_failed": chunk_failed,
            "partial_preview": partial_preview,
            "updated_at_iso": updated_at_iso,
            "trace_id": trace_id,
            "force": force,
        }
        if await self._delegate("delivery", **kwargs):
            return
        builder = _BUILDERS[self._platform][1]
        message = builder(**kwargs)
        kicker: Any = AsyncKicker(
            task_name=_MESSAGE_TYPES[self._platform][1],
            broker=broker,
            labels={"queue_name": self._queue_name("delivery")},
        )
        await kicker.kiq(message.model_dump(mode="json"))

    async def publish_media_ingest(
        self,
        *,
        chat_id: str,
        file_id: str,
        filename: str,
        file_size_bytes: int,
        trace_id: str,
    ) -> None:
        kwargs: dict[str, Any] = {
            "chat_id": chat_id,
            "file_id": file_id,
            "filename": filename,
            "file_size_bytes": file_size_bytes,
            "trace_id": trace_id,
        }
        if await self._delegate("media_ingest", **kwargs):
            return
        builder = _BUILDERS[self._platform][2]
        message = builder(**kwargs)
        kicker: Any = AsyncKicker(
            task_name=_MESSAGE_TYPES[self._platform][2],
            broker=broker,
            labels={"queue_name": self._queue_name("media_ingest")},
        )
        await kicker.kiq(message.model_dump(mode="json"))
