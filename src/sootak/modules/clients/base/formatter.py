from datetime import UTC, datetime
from typing import ClassVar

from sootak.modules.clients.base.contracts import (
    DeliveryMarkup,
    DeliveryMarkupButton,
    RequestStage,
    RequestStatusView,
)


class BaseStatusFormatter:
    stage_labels: ClassVar[dict[RequestStage, str]] = {}
    title_text: ClassVar[str] = "درخواست رونویسی"
    status_prefix: ClassVar[str] = "وضعیت"
    progress_prefix: ClassVar[str] = "پیشرفت"
    # User-facing copy: "chunk" is engineering jargon; Persian users see
    # sections/parts of their audio instead.
    chunks_prefix: ClassVar[str] = "بخش‌های پردازش‌شده"
    failed_chunks_prefix: ClassVar[str] = "ناموفق"
    updated_prefix: ClassVar[str] = "آخرین به‌روزرسانی"
    refresh_label: ClassVar[str] = "🔄 به‌روزرسانی وضعیت"
    cancel_label: ClassVar[str] = "✖️ لغو درخواست"

    @classmethod
    def stage_label(cls, stage: RequestStage) -> str:
        return cls.stage_labels.get(stage, "در حال پردازش")

    @staticmethod
    def latest_transcript_snippet(text: str | None, *, max_chars: int = 90) -> str:
        normalized = (text or "").strip()
        if not normalized:
            return "هنوز بخشی از متن ثبت نشده است."
        if len(normalized) <= max_chars:
            return normalized
        return f"...{normalized[-max_chars:]}"

    @staticmethod
    def format_updated_at_human(updated_at_iso: str) -> str:
        try:
            parsed = datetime.fromisoformat(updated_at_iso.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
        except ValueError:
            return "نامشخص"

        delta_sec = max(0, int((datetime.now(tz=UTC) - parsed.astimezone(UTC)).total_seconds()))
        if delta_sec < 5:
            return "همین حالا"
        if delta_sec < 60:
            return f"{delta_sec} ثانیه پیش"
        minutes = delta_sec // 60
        if minutes < 60:
            return f"{minutes} دقیقه پیش"
        hours = minutes // 60
        if hours < 24:
            return f"{hours} ساعت پیش"
        days = hours // 24
        return f"{days} روز پیش"

    def render_status_card(self, *, view: RequestStatusView) -> tuple[str, DeliveryMarkup]:
        stage_label = self.stage_label(view.stage)
        lines = [
            self.title_text,
            f"{self.status_prefix}: {stage_label}",
            f"{self.progress_prefix}: {view.progress_percentage}%",
            (
                f"{self.chunks_prefix}: {view.chunk_done}/{view.chunk_total} "
                f"({self.failed_chunks_prefix}: {view.chunk_failed})"
            ),
            f"{self.updated_prefix}: {self.format_updated_at_human(view.updated_at_iso)}",
        ]
        text = "\n".join(lines)

        rows: list[list[DeliveryMarkupButton]] = [
            [DeliveryMarkupButton(label=self.refresh_label, action=f"refresh:{view.transcription_id}")],
        ]
        if view.stage in {
            RequestStage.UPLOADING,
            RequestStage.QUEUED,
            RequestStage.PROCESSING,
            RequestStage.PARTIAL_AVAILABLE,
        }:
            rows.append(
                [DeliveryMarkupButton(label=self.cancel_label, action=f"cancel:{view.transcription_id}")]
            )

        return text, DeliveryMarkup(rows=rows)
