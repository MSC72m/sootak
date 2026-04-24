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
    def render_status_card(self, *, view: RequestStatusView) -> tuple[str, DeliveryMarkup]:
        stage_label = _STAGE_LABELS.get(view.stage, "در حال پردازش")
        lines = [
            "درخواست رونویسی",
            f"وضعیت: {stage_label}",
            f"پیشرفت: {view.progress_percentage}%",
            f"چانک ها: {view.chunk_done}/{view.chunk_total} (خطا: {view.chunk_failed})",
        ]
        if view.partial_preview:
            lines.append(f"پیش نمایش: {view.partial_preview[:180]}")
        lines.append(f"بروزرسانی: {view.updated_at_iso}")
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
