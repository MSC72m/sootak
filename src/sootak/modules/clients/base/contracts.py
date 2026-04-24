from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol


class AdapterCommandType(StrEnum):
    START = "start"
    NEW = "new"
    STATUS = "status"
    HISTORY = "history"
    CANCEL = "cancel"
    SETTINGS = "settings"
    HELP = "help"
    APP = "app"
    PRIVACY = "privacy"
    REFRESH = "refresh"
    MEDIA = "media"
    UNKNOWN = "unknown"


class RequestStage(StrEnum):
    UPLOADING = "uploading"
    QUEUED = "queued"
    PROCESSING = "processing"
    PARTIAL_AVAILABLE = "partial_available"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELED = "canceled"


@dataclass(slots=True, frozen=True)
class AdapterMessageContext:
    platform: str
    chat_id: str
    user_id: str
    message_id: str | None
    callback_id: str | None
    update_id: str


@dataclass(slots=True, frozen=True)
class AdapterCommand:
    command_type: AdapterCommandType
    context: AdapterMessageContext
    text: str | None = None
    media_file_id: str | None = None
    transcription_id: str | None = None


@dataclass(slots=True, frozen=True)
class RequestStatusView:
    transcription_id: str
    stage: RequestStage
    progress_percentage: int
    chunk_total: int
    chunk_done: int
    chunk_failed: int
    partial_preview: str | None
    updated_at_iso: str


@dataclass(slots=True, frozen=True)
class DeliveryMarkupButton:
    label: str
    action: str


@dataclass(slots=True, frozen=True)
class DeliveryMarkup:
    rows: list[list[DeliveryMarkupButton]]


class AdapterFormatterPort(Protocol):
    def render_status_card(self, *, view: RequestStatusView) -> tuple[str, DeliveryMarkup]: ...


class AdapterDeliveryPort(Protocol):
    async def send_message(
        self,
        *,
        chat_id: str,
        text: str,
        markup: DeliveryMarkup | None = None,
    ) -> str: ...

    async def edit_message(
        self,
        *,
        chat_id: str,
        message_id: str,
        text: str,
        markup: DeliveryMarkup | None = None,
    ) -> None: ...


class AdapterStateStorePort(Protocol):
    async def get_status_message_id(self, *, platform: str, chat_id: str, transcription_id: str) -> str | None: ...

    async def set_status_message_id(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
        message_id: str,
    ) -> None: ...

    async def get_last_render_hash(self, *, platform: str, chat_id: str, transcription_id: str) -> str | None: ...

    async def set_last_render_hash(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
        render_hash: str,
    ) -> None: ...

    async def get_last_edit_ts(self, *, platform: str, chat_id: str, transcription_id: str) -> float | None: ...

    async def set_last_edit_ts(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
        timestamp_sec: float,
    ) -> None: ...

    async def get_active_transcription_id(self, *, platform: str, chat_id: str) -> str | None: ...

    async def set_active_transcription_id(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
    ) -> None: ...

    async def clear_active_transcription_id(self, *, platform: str, chat_id: str) -> None: ...

    async def get_transcription_chat_id(self, *, platform: str, transcription_id: str) -> str | None: ...

    async def set_transcription_chat_id(
        self,
        *,
        platform: str,
        transcription_id: str,
        chat_id: str,
    ) -> None: ...
