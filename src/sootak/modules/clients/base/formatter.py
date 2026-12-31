from datetime import UTC, datetime
from typing import ClassVar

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


_PLAN_NAMES_PERSIAN = {"basic": "پایه", "pro": "حرفه‌ای", "enterprise": "سازمانی"}


def plan_name_persian(tier: str) -> str:
    """Persian display name for a billing plan tier (falls back to the tier)."""
    return _PLAN_NAMES_PERSIAN.get(tier, tier)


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
            [
                DeliveryMarkupButton(
                    label=self.refresh_label, action=f"refresh:{view.transcription_id}"
                )
            ],
        ]
        if view.stage in {
            RequestStage.UPLOADING,
            RequestStage.QUEUED,
            RequestStage.PROCESSING,
            RequestStage.PARTIAL_AVAILABLE,
        }:
            rows.append(
                [
                    DeliveryMarkupButton(
                        label=self.cancel_label, action=f"cancel:{view.transcription_id}"
                    )
                ]
            )

        return text, DeliveryMarkup(rows=rows)


_STAGE_LABELS: dict[RequestStage, str] = {
    RequestStage.UPLOADING: "در حال بارگذاری",
    RequestStage.QUEUED: "در صف پردازش",
    RequestStage.PROCESSING: "در حال پردازش",
    RequestStage.PARTIAL_AVAILABLE: "متن اولیه آماده است",
    RequestStage.COMPLETED: "تکمیل شد",
    RequestStage.FAILED: "ناموفق",
    RequestStage.CANCELED: "لغو شد",
}


_REPLY_KEYBOARD: list[list[str]] = [
    ["🎙 شروع رونویسی", "📂 آرشیو من"],
    ["🧠 هوش مصنوعی", "💳 کیف پول"],
    ["❓ راهنما"],
]


def reply_keyboard() -> list[list[str]]:
    return _REPLY_KEYBOARD


_WELCOME_TEXT = (
    "سلام! به سوتک خوش اومدی 🎉\n\n"
    "🎙 کافیه یه ویس یا فایل صوتی بفرستی تا متنش رو تحویل بگیری.\n\n"
    "🎁 حساب جدید؟ اعتبار هدیه گرفتی — اولین رونویسی‌هات رایگانه!\n"
    "بعدش می‌تونی متن رو خلاصه کنی، ترجمه کنی یا وظایفش رو استخراج کنی."
)


class PlatformStatusFormatter(BaseStatusFormatter):
    stage_labels = _STAGE_LABELS
    credits_used_prefix = "اعتبار مصرف شده"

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
        ]

        if view.chunk_done > 0 or view.stage == RequestStage.COMPLETED:
            credits_used, minutes_used = self._calculate_credits_used(
                chunk_done=view.chunk_done,
                chunk_total=view.chunk_total,
                stage=view.stage,
            )
            if credits_used > 0:
                lines.append(
                    f"{self.credits_used_prefix} (تخمینی): {credits_used} واحد "
                    f"(حدود {minutes_used:.1f} دقیقه)"
                )

        lines.append(f"{self.updated_prefix}: {self.format_updated_at_human(view.updated_at_iso)}")

        text = "\n".join(lines)

        rows: list[list[DeliveryMarkupButton]] = [
            [
                DeliveryMarkupButton(
                    label=self.refresh_label, action=f"refresh:{view.transcription_id}"
                )
            ],
        ]
        if view.stage in {
            RequestStage.UPLOADING,
            RequestStage.QUEUED,
            RequestStage.PROCESSING,
            RequestStage.PARTIAL_AVAILABLE,
        }:
            rows.append(
                [
                    DeliveryMarkupButton(
                        label=self.cancel_label, action=f"cancel:{view.transcription_id}"
                    )
                ]
            )
        elif view.stage == RequestStage.COMPLETED:
            rows.append(
                [
                    DeliveryMarkupButton(
                        label="📜 متن کامل", action=f"nav:text:{view.transcription_id}"
                    )
                ]
            )
            rows.append(
                [
                    DeliveryMarkupButton(
                        label="🔮 ابزارهای هوشمند", action=f"nav:ai:{view.transcription_id}"
                    )
                ]
            )
            rows.append(
                [
                    DeliveryMarkupButton(
                        label="📎 دریافت خروجی", action=f"nav:export:{view.transcription_id}"
                    )
                ]
            )
            rows.append(
                [
                    DeliveryMarkupButton(
                        label="📊 وضعیت و جزئیات", action=f"nav:details:{view.transcription_id}"
                    )
                ]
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


class PlatformNavFormatter:
    """Renders the canonical editable navigation message for a completed transcription.

    ``ai_in_bot`` / ``in_bot_purchase`` select the full in-bot flow (Bale:
    summary/tasks/translation callbacks and purchase buttons) versus the
    MiniApp-deep-link flow (Telegram).
    """

    def __init__(self, *, ai_in_bot: bool = False, in_bot_purchase: bool = False) -> None:
        self._ai_in_bot = ai_in_bot
        self._in_bot_purchase = in_bot_purchase

    @staticmethod
    def _nav_back_row(transcription_id: str) -> list[DeliveryMarkupButton]:
        return [
            DeliveryMarkupButton(label="🔙 برگشت", action=f"nav:root:{transcription_id}"),
            DeliveryMarkupButton(label="🏠 خانه", action="nav:home"),
        ]

    def render_result_root(self, *, transcription_id: str) -> NavPageRender:
        text = "🎯 نتیجه آماده ست!\nهر کاری می‌خوای با متن انجام بدم؟"
        markup = DeliveryMarkup(
            rows=[
                [DeliveryMarkupButton(label="📜 متن کامل", action=f"nav:text:{transcription_id}")],
                [
                    DeliveryMarkupButton(
                        label="🔮 ابزارهای هوشمند", action=f"nav:ai:{transcription_id}"
                    )
                ],
                [
                    DeliveryMarkupButton(
                        label="📎 دریافت خروجی", action=f"nav:export:{transcription_id}"
                    )
                ],
                [
                    DeliveryMarkupButton(
                        label="📊 وضعیت و جزئیات", action=f"nav:details:{transcription_id}"
                    )
                ],
                [DeliveryMarkupButton(label="🏠 خانه", action="nav:home")],
            ]
        )
        return NavPageRender(text=text, markup=markup, page_type=NavPageType.ROOT)

    def render_text_page(self, *, transcription_id: str) -> NavPageRender:
        text = "📜 متن کامل رونویسی"
        markup = DeliveryMarkup(
            rows=[
                [
                    DeliveryMarkupButton(
                        label="📖 خواندن متن کامل", action=f"result:{transcription_id}"
                    )
                ],
                self._nav_back_row(transcription_id),
            ]
        )
        return NavPageRender(text=text, markup=markup, page_type=NavPageType.TEXT)

    def render_ai_page(self, *, transcription_id: str) -> NavPageRender:
        if self._ai_in_bot:
            text = "🔮 ابزارهای هوشمند\nروی متن چت چه کاری می‌خوای انجام بدم؟"
            markup = DeliveryMarkup(
                rows=[
                    [
                        DeliveryMarkupButton(
                            label="📝 خلاصه هوشمند", action=f"summary:{transcription_id}"
                        )
                    ],
                    [
                        DeliveryMarkupButton(
                            label="🌍 ترجمه", action=f"translation:{transcription_id}"
                        )
                    ],
                    [
                        DeliveryMarkupButton(
                            label="🎯 استخراج وظایف", action=f"tasks:{transcription_id}"
                        )
                    ],
                    self._nav_back_row(transcription_id),
                ]
            )
            return NavPageRender(text=text, markup=markup, page_type=NavPageType.AI)
        # AI tools live in the MiniApp: the button deep-links there instead
        # of starting an in-bot billing flow.
        text = (
            "🔮 ابزارهای هوشمند\n"
            "خلاصه، ترجمه و استخراج وظایف از متن رونویسی در مینی‌اپ سوتک انجام می‌شن."
        )
        markup = DeliveryMarkup(
            rows=[
                [
                    DeliveryMarkupButton(
                        label="📱 باز کردن مینی‌اپ", action=f"open_app:ai:{transcription_id}"
                    )
                ],
                self._nav_back_row(transcription_id),
            ]
        )
        return NavPageRender(text=text, markup=markup, page_type=NavPageType.AI)

    def render_export_page(self, *, transcription_id: str) -> NavPageRender:
        text = "📎 دریافت خروجی"
        markup = DeliveryMarkup(
            rows=[
                [DeliveryMarkupButton(label="📄 دریافت متن", action=f"result:{transcription_id}")],
                self._nav_back_row(transcription_id),
            ]
        )
        return NavPageRender(text=text, markup=markup, page_type=NavPageType.EXPORT)

    def render_details_page(self, *, transcription_id: str) -> NavPageRender:
        text = "📊 وضعیت و جزئیات درخواست"
        markup = DeliveryMarkup(
            rows=[
                [
                    DeliveryMarkupButton(
                        label="📊 مشاهده وضعیت", action=f"status:{transcription_id}"
                    )
                ],
                self._nav_back_row(transcription_id),
            ]
        )
        return NavPageRender(text=text, markup=markup, page_type=NavPageType.DETAILS)

    def render_home_page(self) -> NavPageRender:
        text = "🏠 منوی اصلی\nیه ویس بفرست تا رونویسیش کنم، یا از گزینه‌های زیر استفاده کن:"
        markup = DeliveryMarkup(
            rows=[
                [DeliveryMarkupButton(label="📂 آرشیو من", action="nav:history_root")],
                [DeliveryMarkupButton(label="💳 کیف پول", action="nav:billing")],
            ]
        )
        return NavPageRender(text=text, markup=markup, page_type=NavPageType.HOME)

    def render_billing_page(self) -> NavPageRender:
        if self._in_bot_purchase:
            text = "💳 کیف پول و پلن‌ها"
            markup = DeliveryMarkup(
                rows=[
                    [DeliveryMarkupButton(label="💰 شارژ کیف پول", action="balance")],
                    [DeliveryMarkupButton(label="📦 خرید پلن", action="plans")],
                    [DeliveryMarkupButton(label="🔙 برگشت", action="nav:home")],
                ]
            )
            return NavPageRender(text=text, markup=markup, page_type=NavPageType.BILLING)
        text = "💳 کیف پول و پلن‌ها\nخرید و شارژ از داخل مینی‌اپ انجام می‌شود."
        markup = DeliveryMarkup(
            rows=[
                [DeliveryMarkupButton(label="💰 موجودی من", action="balance")],
                [DeliveryMarkupButton(label="📦 مشاهده پلن‌ها", action="open_app:plans")],
                [DeliveryMarkupButton(label="🔙 برگشت", action="nav:home")],
            ]
        )
        return NavPageRender(text=text, markup=markup, page_type=NavPageType.BILLING)

    def render_history_root(self, *, items: list[HistoryItemSummary]) -> NavPageRender:
        if not items:
            text = "📂 آرشیوت خالیه!\nهنوز هیچ رونویسی نکردی."
            markup = DeliveryMarkup(
                rows=[[DeliveryMarkupButton(label="🏠 خانه", action="nav:home")]]
            )
            return NavPageRender(text=text, markup=markup, page_type=NavPageType.HISTORY_ROOT)

        lines = ["📂 آرشیو رونویسی‌ها", "روی هر کدوم بزن تا جزئیاتش رو ببینی:"]
        rows: list[list[DeliveryMarkupButton]] = []
        for item in items:
            # Buttons are unreadable beyond ~30 chars; show state + a short
            # content hint instead of five identical «تکمیل شد • 100%» rows.
            snippet = (item.snippet or "").strip()
            if snippet and not snippet.startswith("هنوز"):
                short = snippet[:24].strip()
                label = f"{item.stage_label} • {short}…"
            else:
                label = item.stage_label
            rows.append(
                [
                    DeliveryMarkupButton(
                        label=label, action=f"nav:history_item:{item.transcription_id}"
                    )
                ]
            )
        rows.append([DeliveryMarkupButton(label="🏠 خانه", action="nav:home")])
        markup = DeliveryMarkup(rows=rows)
        return NavPageRender(
            text="\n".join(lines), markup=markup, page_type=NavPageType.HISTORY_ROOT
        )

    def render_history_item(
        self, *, transcription_id: str, item: HistoryItemSummary
    ) -> NavPageRender:
        text = f"📂 جزئیات رونویسی\nوضعیت: {item.stage_label} • {item.progress}\n{item.snippet}"
        markup = DeliveryMarkup(
            rows=[
                [DeliveryMarkupButton(label="📜 متن کامل", action=f"nav:text:{transcription_id}")],
                [
                    DeliveryMarkupButton(
                        label="🔮 ابزارهای هوشمند", action=f"nav:ai:{transcription_id}"
                    )
                ],
                [
                    DeliveryMarkupButton(
                        label="📎 دریافت خروجی", action=f"nav:export:{transcription_id}"
                    )
                ],
                [
                    DeliveryMarkupButton(
                        label="📊 وضعیت و جزئیات", action=f"nav:details:{transcription_id}"
                    )
                ],
                [
                    DeliveryMarkupButton(label="🔙 آرشیو", action="nav:history_root"),
                    DeliveryMarkupButton(label="🏠 خانه", action="nav:home"),
                ],
            ]
        )
        return NavPageRender(text=text, markup=markup, page_type=NavPageType.HISTORY_ITEM)
