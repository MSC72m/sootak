from sqlalchemy.ext.asyncio import AsyncSession

from sootak.common.ids import new_id
from sootak.modules.transcription.domain.events import TranscriptionEvent
from sootak.modules.transcription.domain.events import TranscriptionEventType
from sootak.modules.transcription.infrastructure.models import TranscriptionEventModel


class SqlAlchemyEventStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def add_event(
        self,
        *,
        transcription_id: str,
        trace_id: str,
        event_type: TranscriptionEventType,
        payload: dict[str, object],
        event_version: int = 1,
    ) -> None:
        self._session.add(
            TranscriptionEventModel(
                id=new_id("evt"),
                transcription_id=transcription_id,
                event_type=event_type,
                event_version=event_version,
                payload=payload,
                trace_id=trace_id,
            )
        )

    def add_domain_event(self, *, event: TranscriptionEvent) -> None:
        self.add_event(
            transcription_id=event.transcription_id,
            trace_id=event.trace_id,
            event_type=event.event_type,
            payload=event.payload,
            event_version=event.event_version,
        )
