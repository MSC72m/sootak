from sootak.modules.clients.base.contracts import DeliveryMarkup, RequestStage, RequestStatusView
from sootak.modules.clients.base.state_store import BaseAdapterStateStore
from sootak.modules.clients.bale.service import BaleAdapterService


class _FakePersistentStateStore(BaseAdapterStateStore):
    def __init__(self) -> None:
        super().__init__(namespace="test_adapter_state", ttl_sec=3600)
        self._store: dict[str, str] = {}

    async def _get_value(self, *, key: str) -> str | None:
        return self._store.get(key)

    async def _set_value(self, *, key: str, value: str, ttl_sec: int) -> None:
        del ttl_sec
        self._store[key] = value


class _FakeDelivery:
    def __init__(self) -> None:
        self._next_message_id = 100

    async def send_message(
        self,
        *,
        chat_id: str,
        text: str,
        markup: DeliveryMarkup | None = None,
    ) -> str:
        del chat_id, text, markup
        self._next_message_id += 1
        return str(self._next_message_id)

    async def edit_message(
        self,
        *,
        chat_id: str,
        message_id: str,
        text: str,
        markup: DeliveryMarkup | None = None,
    ) -> None:
        del chat_id, message_id, text, markup


async def test_bale_status_card_is_created_and_reused() -> None:
    service = BaleAdapterService(
        state_store=_FakePersistentStateStore(),
        delivery=_FakeDelivery(),
    )
    first_view = RequestStatusView(
        transcription_id="trn_1",
        stage=RequestStage.PROCESSING,
        progress_percentage=40,
        chunk_total=10,
        chunk_done=4,
        chunk_failed=0,
        partial_preview="این یک پیش نمایش کوتاه است",
        updated_at_iso="2026-04-21T10:00:00Z",
    )

    second_view = RequestStatusView(
        transcription_id="trn_1",
        stage=RequestStage.PROCESSING,
        progress_percentage=41,
        chunk_total=10,
        chunk_done=4,
        chunk_failed=0,
        partial_preview="این یک پیش نمایش کوتاه است",
        updated_at_iso="2026-04-21T10:00:01Z",
    )

    msg1 = await service.upsert_status_card(chat_id="123", view=first_view, force=True)
    msg2 = await service.upsert_status_card(chat_id="123", view=second_view)

    assert msg1 == "101"
    assert msg2 == msg1
