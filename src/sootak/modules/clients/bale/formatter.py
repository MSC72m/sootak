from datetime import UTC, datetime

from sootak.modules.clients.base.contracts import (
    DeliveryMarkup,
    DeliveryMarkupButton,
    RequestStage,
    RequestStatusView,
)


_STAGE_LABELS: dict[RequestStage, str] = {
    RequestStage.UPLOADING: "در حال بارگذاری",
    RequestStage.QUEUED: "در صف پردازش",
    RequestStage.PROCESSING: "در حال پردازش",
    RequestStage.PARTIAL_AVAILABLE: "متن اولیه آماده است",
    RequestStage.COMPLETED: "تکمیل شد",
    RequestStage.FAILED: "ناموفق",
    RequestStage.CANCELED: "لغو شد",
}


class BaleStatusFormatter:
    @staticmethod
    def _format_updated_at_human(updated_at_iso: str) -> str:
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
        stage_label = _STAGE_LABELS.get(view.stage, "در حال پردازش")
        lines = [
            "درخواست رونویسی",
            f"وضعیت: {stage_label}",
            f"پیشرفت: {view.progress_percentage}%",
            f"چانک ها: {view.chunk_done}/{view.chunk_total} (خطا: {view.chunk_failed})",
        ]
        lines.append("")
        if view.partial_preview and view.partial_preview.strip():
            lines.append(view.partial_preview.strip())
        else:
            lines.append("متن در حال آماده سازی است...")
        lines.append("")
        lines.append(f"بروزرسانی: {self._format_updated_at_human(view.updated_at_iso)}")
        text = "\n".join(lines)

        rows: list[list[DeliveryMarkupButton]] = [
            [DeliveryMarkupButton(label="بروزرسانی وضعیت", action="refresh")],
        ]
        if view.stage in {
            RequestStage.UPLOADING,
            RequestStage.QUEUED,
            RequestStage.PROCESSING,
            RequestStage.PARTIAL_AVAILABLE,
        }:
            rows.append([DeliveryMarkupButton(label="لغو درخواست", action="cancel")])
        if view.stage == RequestStage.COMPLETED:
            rows.append(
                [
                    DeliveryMarkupButton(label="نمایش متن کامل", action="result"),
                    DeliveryMarkupButton(label="باز کردن در مینی اپ", action="open_app"),
                ]
            )
        return text, DeliveryMarkup(rows=rows)
