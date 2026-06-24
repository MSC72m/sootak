from sootak.common.config import get_settings
from sootak.modules.clients.base.contracts import (
    DeliveryMarkup,
    DeliveryMarkupButton,
    HistoryItemSummary,
    NavPageRender,
    NavPageType,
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
            rows.append(
                [DeliveryMarkupButton(label="📄 متن", action=f"nav:text:{view.transcription_id}")]
            )
            rows.append(
                [DeliveryMarkupButton(label="✨ پردازش", action=f"nav:ai:{view.transcription_id}")]
            )
            rows.append(
                [DeliveryMarkupButton(label="📤 خروجی", action=f"nav:export:{view.transcription_id}")]
            )
            rows.append(
                [DeliveryMarkupButton(label="ℹ️ جزئیات", action=f"nav:details:{view.transcription_id}")]
            )

        return text, DeliveryMarkup(rows=rows)

    @staticmethod
    def _calculate_credits_used(
        chunk_done: int,
        chunk_total: int,
        stage: RequestStage,
    ) -> tuple[int, float]:
        settings = get_settings()
        cost_per_minute = settings.billing_transcription_cost_per_minute

        estimated_seconds_per_chunk = 30

        if stage == RequestStage.COMPLETED and chunk_total > 0:
            total_seconds = chunk_total * estimated_seconds_per_chunk
        elif chunk_done > 0:
            total_seconds = chunk_done * estimated_seconds_per_chunk
        else:
            return 0, 0.0

        minutes = total_seconds / 60.0
        credits = int(minutes * cost_per_minute)

        return credits, minutes


class BaleNavFormatter:
    """Renders the canonical editable navigation message for a completed transcription."""

    @staticmethod
    def _nav_back_row(transcription_id: str) -> list[DeliveryMarkupButton]:
        return [
            DeliveryMarkupButton(label="🔙 برگشت", action=f"nav:root:{transcription_id}"),
            DeliveryMarkupButton(label="🏠 خانه", action="nav:home"),
        ]

    def render_result_root(self, *, transcription_id: str) -> NavPageRender:
        text = (
            "📄 نتیجه رونویسی آماده است.\n"
            "از دکمه‌های زیر یکی را انتخاب کنید."
        )
        markup = DeliveryMarkup(
            rows=[
                [DeliveryMarkupButton(label="📄 متن", action=f"nav:text:{transcription_id}")],
                [DeliveryMarkupButton(label="✨ پردازش", action=f"nav:ai:{transcription_id}")],
                [DeliveryMarkupButton(label="📤 خروجی", action=f"nav:export:{transcription_id}")],
                [DeliveryMarkupButton(label="ℹ️ جزئیات", action=f"nav:details:{transcription_id}")],
                [DeliveryMarkupButton(label="🏠 خانه", action="nav:home")],
            ]
        )
        return NavPageRender(text=text, markup=markup, page_type=NavPageType.ROOT)

    def render_text_page(self, *, transcription_id: str) -> NavPageRender:
        text = (
            "📄 مشاهده متن کامل رونویسی"
        )
        markup = DeliveryMarkup(
            rows=[
                [DeliveryMarkupButton(label="مشاهده متن کامل", action=f"result:{transcription_id}")],
                self._nav_back_row(transcription_id),
            ]
        )
        return NavPageRender(text=text, markup=markup, page_type=NavPageType.TEXT)

    def render_ai_page(self, *, transcription_id: str) -> NavPageRender:
        text = (
            "✨ ابزارهای پردازش متن\n"
            "گزینه مورد نظر را انتخاب کنید."
        )
        markup = DeliveryMarkup(
            rows=[
                [DeliveryMarkupButton(label="خلاصه", action=f"summary:{transcription_id}")],
                [DeliveryMarkupButton(label="ترجمه", action=f"translation:{transcription_id}")],
                [DeliveryMarkupButton(label="استخراج نکات", action=f"tasks:{transcription_id}")],
                self._nav_back_row(transcription_id),
            ]
        )
        return NavPageRender(text=text, markup=markup, page_type=NavPageType.AI)

    def render_export_page(self, *, transcription_id: str) -> NavPageRender:
        text = (
            "📤 خروجی و اشتراک‌گذاری"
        )
        markup = DeliveryMarkup(
            rows=[
                [DeliveryMarkupButton(label="مشاهده متن کامل", action=f"result:{transcription_id}")],
                self._nav_back_row(transcription_id),
            ]
        )
        return NavPageRender(text=text, markup=markup, page_type=NavPageType.EXPORT)

    def render_details_page(self, *, transcription_id: str) -> NavPageRender:
        text = (
            "ℹ️ جزئیات و مدیریت درخواست"
        )
        markup = DeliveryMarkup(
            rows=[
                [DeliveryMarkupButton(label="📄 وضعیت", action=f"status:{transcription_id}")],
                self._nav_back_row(transcription_id),
            ]
        )
        return NavPageRender(text=text, markup=markup, page_type=NavPageType.DETAILS)

    def render_billing_page(self) -> NavPageRender:
        text = (
            "💳 اعتبار و پلن"
        )
        markup = DeliveryMarkup(
            rows=[
                [DeliveryMarkupButton(label="شارژ کیف پول", action="balance")],
                [DeliveryMarkupButton(label="خرید پلن", action="plans")],
                [DeliveryMarkupButton(label="🔙 برگشت", action="nav:home")],
            ]
        )
        return NavPageRender(text=text, markup=markup, page_type=NavPageType.BILLING)

    def render_history_root(self, *, items: list[HistoryItemSummary]) -> NavPageRender:
        if not items:
            text = "هنوز تاریخچه‌ای وجود ندارد."
            markup = DeliveryMarkup(rows=[self._home_button()])
            return NavPageRender(text=text, markup=markup, page_type=NavPageType.HISTORY_ROOT)

        lines = ["📂 تاریخچه درخواست‌ها", "برای مشاهده جزئیات، روی هر مورد کلیک کنید:"]
        rows: list[list[DeliveryMarkupButton]] = []
        for item in items:
            label = f"{item.stage_label} • {item.progress}"
            rows.append(
                [DeliveryMarkupButton(label=label, action=f"nav:history_item:{item.transcription_id}")]
            )
        rows.append(self._home_button())
        markup = DeliveryMarkup(rows=rows)
        return NavPageRender(text="\n".join(lines), markup=markup, page_type=NavPageType.HISTORY_ROOT)

    def render_history_item(self, *, transcription_id: str, item: HistoryItemSummary) -> NavPageRender:
        text = (
            f"📂 جزئیات درخواست\n"
            f"وضعیت: {item.stage_label} • {item.progress}\n"
            f"{item.snippet}"
        )
        markup = DeliveryMarkup(
            rows=[
                [DeliveryMarkupButton(label="📄 متن", action=f"nav:text:{transcription_id}")],
                [DeliveryMarkupButton(label="✨ پردازش", action=f"nav:ai:{transcription_id}")],
                [DeliveryMarkupButton(label="📤 خروجی", action=f"nav:export:{transcription_id}")],
                [DeliveryMarkupButton(label="ℹ️ جزئیات", action=f"nav:details:{transcription_id}")],
                [DeliveryMarkupButton(label="🔙 تاریخچه", action="nav:history_root"),
                 DeliveryMarkupButton(label="🏠 خانه", action="nav:home")],
            ]
        )
        return NavPageRender(text=text, markup=markup, page_type=NavPageType.HISTORY_ITEM)
