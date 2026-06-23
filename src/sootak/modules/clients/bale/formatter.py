from sootak.common.config import get_settings
from sootak.modules.clients.base.contracts import (
    DeliveryMarkup,
    DeliveryMarkupButton,
    RequestStage,
    RequestStatusView,
)
from sootak.modules.clients.base.formatter import BaseStatusFormatter


_STAGE_LABELS: dict[RequestStage, str] = {
    RequestStage.UPLOADING: "در حال بارگذاری",
    RequestStage.QUEUED: "در صف پردازش",
    RequestStage.PROCESSING: "در حال پردازش",
    RequestStage.PARTIAL_AVAILABLE: "متن اولیه آماده است",
    RequestStage.COMPLETED: "تکمیل شد",
    RequestStage.FAILED: "ناموفق",
    RequestStage.CANCELED: "لغو شد",
}


class BaleStatusFormatter(BaseStatusFormatter):
    stage_labels = _STAGE_LABELS
    credits_used_prefix = "اعتبار مصرف شده"

    def render_status_card(self, *, view: RequestStatusView) -> tuple[str, DeliveryMarkup]:
        """Render status card with credit deduction information."""
        stage_label = self.stage_label(view.stage)
        lines = [
            self.title_text,
            f"{self.status_prefix}: {stage_label}",
            f"{self.progress_prefix}: {view.progress_percentage}%",
            (
                f"{self.chunks_prefix}: {view.chunk_done}/{view.chunk_total} "
                f"({self.failed_chunks_prefix}: {view.chunk_failed})"
            ),
        ]

        # Add credit deduction information if chunks are being processed
        if view.chunk_done > 0 or view.stage == RequestStage.COMPLETED:
            credits_used, minutes_used = self._calculate_credits_used(
                chunk_done=view.chunk_done,
                chunk_total=view.chunk_total,
                stage=view.stage,
            )
            if credits_used > 0:
                lines.append(f"{self.credits_used_prefix}: {credits_used} (~{minutes_used:.1f} دقیقه)")

        lines.append(f"{self.updated_prefix}: {self.format_updated_at_human(view.updated_at_iso)}")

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
        elif view.stage == RequestStage.COMPLETED:
            rows.extend(
                [
                    [DeliveryMarkupButton(label="متن کامل", action=f"result:{view.transcription_id}")],
                    [DeliveryMarkupButton(label="خلاصه", action=f"summary:{view.transcription_id}")],
                    [DeliveryMarkupButton(label="وظایف", action=f"tasks:{view.transcription_id}")],
                    [DeliveryMarkupButton(label="ترجمه", action=f"translation_lang:{view.transcription_id}")],
                ]
            )

        return text, DeliveryMarkup(rows=rows)

    @staticmethod
    def _calculate_credits_used(
        chunk_done: int,
        chunk_total: int,
        stage: RequestStage,
    ) -> tuple[int, float]:
        """
        Calculate credits used based on completed chunks for real-time display.

        This provides a real-time estimation of credits consumed during transcription
        processing. The calculation is based on chunk completion progress and updates
        as each chunk is processed, giving users immediate feedback on their spending.

        Implementation Notes:
        - Uses an estimated 30 seconds per chunk (configurable via chunk_target_sec)
        - For in-progress transcriptions, calculates based on completed chunks
        - For completed transcriptions, uses total chunks for final accuracy
        - Actual credit deduction happens asynchronously in the billing system

        Args:
            chunk_done: Number of chunks successfully processed
            chunk_total: Total number of chunks in the transcription
            stage: Current processing stage of the transcription

        Returns:
            tuple of (credits_used, minutes_equivalent)
            - credits_used: Estimated credits consumed (integer)
            - minutes_equivalent: Equivalent audio duration in minutes (float)

        Examples:
            >>> _calculate_credits_used(5, 10, RequestStage.PROCESSING)
            (25, 2.5)  # 5 chunks * 30 sec = 150 sec = 2.5 min * 10 credits/min

            >>> _calculate_credits_used(10, 10, RequestStage.COMPLETED)
            (50, 5.0)  # Uses total chunks for final calculation
        """
        settings = get_settings()
        cost_per_minute = settings.billing_transcription_cost_per_minute

        # Estimate: assume each chunk is roughly 30 seconds of audio
        # This is a rough approximation for display purposes
        estimated_seconds_per_chunk = 30

        if stage == RequestStage.COMPLETED and chunk_total > 0:
            # Use total chunks for completed transcriptions
            total_seconds = chunk_total * estimated_seconds_per_chunk
        elif chunk_done > 0:
            # Use completed chunks for in-progress transcriptions
            total_seconds = chunk_done * estimated_seconds_per_chunk
        else:
            return 0, 0.0

        minutes = total_seconds / 60.0
        credits = int(minutes * cost_per_minute)

        return credits, minutes
