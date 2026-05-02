import hashlib
import time

from sootak.modules.clients.base.contracts import (
    AdapterDeliveryPermanentError,
    AdapterDeliveryPort,
    AdapterFormatterPort,
    AdapterStateStorePort,
    RequestStatusView,
)
from sootak.platform.metrics.store import get_metrics_store


metrics_store = get_metrics_store()


class AdapterStatusCardService:
    def __init__(
        self,
        *,
        platform: str,
        formatter: AdapterFormatterPort,
        delivery: AdapterDeliveryPort,
        state_store: AdapterStateStorePort,
        min_edit_interval_sec: float = 2.5,
    ) -> None:
        self._platform = platform
        self._formatter = formatter
        self._delivery = delivery
        self._state_store = state_store
        self._min_edit_interval_sec = min_edit_interval_sec

    async def publish_or_edit_status(
        self,
        *,
        chat_id: str,
        view: RequestStatusView,
        force: bool = False,
    ) -> str:
        text, markup = self._formatter.render_status_card(view=view)
        render_hash = hashlib.sha256(f"{text}|{markup}".encode()).hexdigest()

        existing_message_id = await self._state_store.get_status_message_id(
            platform=self._platform,
            chat_id=chat_id,
            transcription_id=view.transcription_id,
        )

        if existing_message_id is None:
            new_message_id = await self._delivery.send_message(chat_id=chat_id, text=text, markup=markup)
            await metrics_store.record(
                metric_name="adapter_status_edit_frequency",
                value=1.0,
                tags={"platform": self._platform, "operation": "send"},
            )
            await self._state_store.set_status_message_id(
                platform=self._platform,
                chat_id=chat_id,
                transcription_id=view.transcription_id,
                message_id=new_message_id,
            )
            await self._state_store.set_last_render_hash(
                platform=self._platform,
                chat_id=chat_id,
                transcription_id=view.transcription_id,
                render_hash=render_hash,
            )
            await self._state_store.set_last_edit_ts(
                platform=self._platform,
                chat_id=chat_id,
                transcription_id=view.transcription_id,
                timestamp_sec=time.monotonic(),
            )
            return new_message_id

        previous_hash = await self._state_store.get_last_render_hash(
            platform=self._platform,
            chat_id=chat_id,
            transcription_id=view.transcription_id,
        )
        if not force and previous_hash == render_hash:
            return existing_message_id

        last_edit_ts = await self._state_store.get_last_edit_ts(
            platform=self._platform,
            chat_id=chat_id,
            transcription_id=view.transcription_id,
        )
        now = time.monotonic()
        if not force and last_edit_ts is not None and now - last_edit_ts < self._min_edit_interval_sec:
            return existing_message_id

        try:
            await self._delivery.edit_message(
                chat_id=chat_id,
                message_id=existing_message_id,
                text=text,
                markup=markup,
            )
            await metrics_store.record(
                metric_name="adapter_status_edit_frequency",
                value=1.0,
                tags={"platform": self._platform, "operation": "edit"},
            )
        except AdapterDeliveryPermanentError:
            raise
        except Exception:
            # Canonical fallback: if edit target is stale/uneditable, replace with a new canonical card.
            replacement_message_id = await self._delivery.send_message(
                chat_id=chat_id,
                text=text,
                markup=markup,
            )
            await metrics_store.record(
                metric_name="adapter_status_edit_frequency",
                value=1.0,
                tags={"platform": self._platform, "operation": "fallback_replace"},
            )
            await self._state_store.set_status_message_id(
                platform=self._platform,
                chat_id=chat_id,
                transcription_id=view.transcription_id,
                message_id=replacement_message_id,
            )
            existing_message_id = replacement_message_id
        await self._state_store.set_last_render_hash(
            platform=self._platform,
            chat_id=chat_id,
            transcription_id=view.transcription_id,
            render_hash=render_hash,
        )
        await self._state_store.set_last_edit_ts(
            platform=self._platform,
            chat_id=chat_id,
            transcription_id=view.transcription_id,
            timestamp_sec=now,
        )
        return existing_message_id
