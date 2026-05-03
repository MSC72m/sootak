"""App command for Bale bot - opens mini app."""

import logging
from typing import TYPE_CHECKING

from sootak.common.config import get_settings
from sootak.modules.clients.base.contracts import DeliveryMarkup, DeliveryMarkupButton

if TYPE_CHECKING:
    from sootak.modules.clients.bale.delivery import BaleDelivery
    from sootak.modules.clients.base.contracts import AdapterStateStorePort


logger = logging.getLogger(__name__)


async def handle_app_command(
    *,
    chat_id: str,
    user_id: str,
    delivery: "BaleDelivery",
    state_store: "AdapterStateStorePort",
    view: str | None = None,
    transcription_id: str | None = None,
) -> None:
    """
    Handle /app command.
    
    Generates mini app URL with deep link and sends message with inline button.
    
    Args:
        chat_id: Chat ID
        user_id: User ID
        delivery: Delivery service
        state_store: State store for getting active transcription
        view: Optional view to open (balance, plans, transactions, etc.)
        transcription_id: Optional transcription ID for deep linking
    """
    settings = get_settings()
    miniapp_url = settings.bale_miniapp_url.strip()
    
    if not miniapp_url:
        await delivery.send_message(
            chat_id=chat_id,
            text="مینی‌اپ هنوز فعال نشده است.",
            markup=None,
        )
        return
    
    # Build deep link URL
    url_parts = [miniapp_url]
    params = []
    
    # Add user_id
    params.append(f"user_id={chat_id}")
    
    # Add view if specified
    if view:
        params.append(f"view={view}")
    
    # Add transcription_id if specified or get active one
    if transcription_id:
        params.append(f"transcription_id={transcription_id}")
    elif not view or view == "result":
        # Try to get active transcription for result view
        active_id = await state_store.get_active_transcription_id(
            platform="bale",
            chat_id=chat_id,
        )
        if active_id and not active_id.startswith("pending:"):
            params.append(f"transcription_id={active_id}")
    
    # Construct final URL
    if params:
        separator = "&" if "?" in miniapp_url else "?"
        full_url = f"{miniapp_url}{separator}{'&'.join(params)}"
    else:
        full_url = miniapp_url
    
    # Determine message based on view
    if view == "balance":
        message = "💰 برای مشاهده موجودی و تاریخچه، داشبورد را باز کنید:"
    elif view == "plans":
        message = "📦 برای مشاهده و خرید پلن‌ها، داشبورد را باز کنید:"
    elif view == "transactions":
        message = "📊 برای مشاهده تراکنش‌ها، داشبورد را باز کنید:"
    else:
        message = "📱 برای باز کردن داشبورد کامل:"
    
    # Create inline button
    markup = DeliveryMarkup(
        rows=[
            [
                DeliveryMarkupButton(
                    label="🚀 باز کردن داشبورد",
                    url=full_url,
                ),
            ],
        ]
    )
    
    await delivery.send_message(
        chat_id=chat_id,
        text=message,
        markup=markup,
    )
    
    logger.info(
        f"App command executed: user_id={user_id}, view={view}, "
        f"transcription_id={transcription_id}"
    )
