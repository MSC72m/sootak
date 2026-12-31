from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol


def display_progress(
    *,
    stage: "RequestStage",
    raw_progress: int,
    chunk_total: int,
    chunk_done: int,
    chunk_failed: int,
) -> int:
    if stage == RequestStage.UPLOADING:
        return 0
    if stage in {RequestStage.QUEUED, RequestStage.PROCESSING, RequestStage.PARTIAL_AVAILABLE}:
        if chunk_total > 0:
            processed = min(chunk_total, max(0, chunk_done + chunk_failed))
            return min(99, 50 + int((processed / chunk_total) * 50))
        return 50
    if stage in {RequestStage.COMPLETED, RequestStage.FAILED, RequestStage.CANCELED}:
        return 100
    return max(0, min(100, raw_progress))


class AdapterDeliveryPermanentError(RuntimeError):
    pass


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


class NavPageType(StrEnum):
    ROOT = "root"
    TEXT = "text"
    AI = "ai"
    EXPORT = "export"
    DETAILS = "details"
    BILLING = "billing"
    HISTORY_ROOT = "history_root"
    HISTORY_ITEM = "history_item"
    HOME = "home"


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


@dataclass(slots=True, frozen=True)
class NavPageRender:
    text: str
    markup: DeliveryMarkup
    page_type: NavPageType


@dataclass(slots=True, frozen=True)
class HistoryItemSummary:
    transcription_id: str
    stage_label: str
    progress: str
    snippet: str


class AdapterFormatterPort(Protocol):
    def render_status_card(self, *, view: RequestStatusView) -> tuple[str, DeliveryMarkup]: ...


class AdapterNavFormatterPort(Protocol):
    def render_result_root(self, *, transcription_id: str) -> NavPageRender: ...

    def render_text_page(self, *, transcription_id: str) -> NavPageRender: ...

    def render_ai_page(self, *, transcription_id: str) -> NavPageRender: ...

    def render_export_page(self, *, transcription_id: str) -> NavPageRender: ...

    def render_details_page(self, *, transcription_id: str) -> NavPageRender: ...

    def render_billing_page(self) -> NavPageRender: ...

    def render_history_root(self, *, items: list[HistoryItemSummary]) -> NavPageRender: ...

    def render_history_item(self, *, transcription_id: str, item: HistoryItemSummary) -> NavPageRender: ...

    def render_home_page(self) -> NavPageRender: ...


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


class StatusCardStatePort(Protocol):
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


class TranscriptionPointerPort(Protocol):
    async def get_active_transcription_id(self, *, platform: str, chat_id: str) -> str | None: ...

    async def set_active_transcription_id(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
    ) -> None: ...

    async def clear_active_transcription_id(self, *, platform: str, chat_id: str) -> None: ...

    async def get_recent_last_transcription_id(self, *, platform: str, chat_id: str) -> str | None: ...

    async def set_recent_last_transcription_id(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
    ) -> None: ...

    async def get_transcription_chat_id(self, *, platform: str, transcription_id: str) -> str | None: ...

    async def set_transcription_chat_id(
        self,
        *,
        platform: str,
        transcription_id: str,
        chat_id: str,
    ) -> None: ...


class StreamStatePort(Protocol):
    async def get_stream_message_id(self, *, platform: str, chat_id: str, transcription_id: str) -> str | None: ...

    async def set_stream_message_id(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
        message_id: str,
    ) -> None: ...

    async def get_last_stream_revision(self, *, platform: str, chat_id: str, transcription_id: str) -> int | None: ...

    async def set_last_stream_revision(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
        revision: int,
    ) -> None: ...

    async def get_last_stream_hash(self, *, platform: str, chat_id: str, transcription_id: str) -> str | None: ...

    async def set_last_stream_hash(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
        stream_hash: str,
    ) -> None: ...

    async def get_stream_segment_count(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
    ) -> int | None: ...

    async def set_stream_segment_count(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
        count: int,
    ) -> None: ...

    async def get_stream_segment_message_id(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
        segment_index: int,
    ) -> str | None: ...

    async def set_stream_segment_message_id(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
        segment_index: int,
        message_id: str,
    ) -> None: ...

    async def get_stream_segment_chars(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
        segment_index: int,
    ) -> int | None: ...

    async def set_stream_segment_chars(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
        segment_index: int,
        char_count: int,
    ) -> None: ...

    async def get_stream_segment_text(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
        segment_index: int,
    ) -> str | None: ...

    async def set_stream_segment_text(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
        segment_index: int,
        text: str,
    ) -> None: ...


class CompletionStatePort(Protocol):
    async def is_completion_result_sent(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
    ) -> bool: ...

    async def mark_completion_result_sent(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
    ) -> None: ...

    async def claim_completion_result_send(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
        ttl_sec: int = 86400,
    ) -> bool: ...


class UpdateLedgerPort(Protocol):
    async def mark_processed_update(
        self,
        *,
        platform: str,
        update_key: str,
        ttl_sec: int = 86400,
    ) -> bool: ...


class NavStatePort(Protocol):
    async def get_nav_message_id(self, *, platform: str, chat_id: str) -> str | None: ...

    async def set_nav_message_id(self, *, platform: str, chat_id: str, message_id: str) -> None: ...

    async def get_nav_transcription_id(self, *, platform: str, chat_id: str) -> str | None: ...

    async def set_nav_transcription_id(self, *, platform: str, chat_id: str, transcription_id: str) -> None: ...

    async def clear_nav_state(self, *, platform: str, chat_id: str) -> None: ...


class ConfirmationStatePort(Protocol):
    async def set_pending_confirmation(
        self,
        *,
        platform: str,
        chat_id: str,
        confirmation_id: str,
        data: dict,
    ) -> None: ...

    async def get_pending_confirmation(
        self,
        *,
        platform: str,
        chat_id: str,
        confirmation_id: str,
    ) -> dict | None: ...

    async def delete_pending_confirmation(
        self,
        *,
        platform: str,
        chat_id: str,
        confirmation_id: str,
    ) -> None: ...

    async def set_pending_audio_bytes(
        self,
        *,
        platform: str,
        chat_id: str,
        confirmation_id: str,
        audio_bytes: bytes,
    ) -> None: ...

    async def get_pending_audio_bytes(
        self,
        *,
        platform: str,
        chat_id: str,
        confirmation_id: str,
    ) -> bytes | None: ...

    async def delete_pending_audio_bytes(
        self,
        *,
        platform: str,
        chat_id: str,
        confirmation_id: str,
    ) -> None: ...

    async def set_confirmation_timeout(
        self,
        *,
        platform: str,
        chat_id: str,
        confirmation_id: str,
        timeout_sec: int,
    ) -> None: ...


class AdapterStateStorePort(
    StatusCardStatePort,
    TranscriptionPointerPort,
    StreamStatePort,
    CompletionStatePort,
    UpdateLedgerPort,
    NavStatePort,
    ConfirmationStatePort,
    Protocol,
):
    """Full adapter-state surface: the composite implementers provide.

    Consumers should depend on the narrowest sub-port they actually use
    (status-card, stream, nav, pointer, completion, ledger, confirmation);
    this composite exists for composition roots and the state-store
    implementation itself.
    """


class InitiateUploadView(Protocol):
    upload_id: str
    total_parts: int


class SignedPartView(Protocol):
    part_number: int
    url: str


class CreatedTranscriptionView(Protocol):
    transcription_id: str


class AdapterBackendApiPort(Protocol):
    async def initiate_upload(self, *, filename: str, size_bytes: int, user_id: str) -> InitiateUploadView: ...

    async def sign_upload_parts(self, *, upload_id: str, total_parts: int) -> list[SignedPartView]: ...

    async def report_upload_progress(self, *, upload_id: str, uploaded_parts: int) -> None: ...

    async def complete_upload(
        self,
        *,
        upload_id: str,
        completed_parts: list[dict[str, object]],
    ) -> None: ...

    async def create_transcription(self, *, upload_id: str) -> CreatedTranscriptionView: ...

    async def get_transcription_status(self, *, transcription_id: str) -> RequestStatusView: ...

    async def cancel_transcription(self, *, transcription_id: str) -> None: ...

    async def get_transcription_result_text(self, *, transcription_id: str) -> str | None: ...
