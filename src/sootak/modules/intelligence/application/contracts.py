from typing import Protocol

from sootak.modules.intelligence.domain.entities import IntelligenceOutput, IntelligenceRun
from sootak.modules.intelligence.domain.enums import IntelligenceOutputType, IntelligenceRunSource
from sootak.modules.transcription.domain.entities import Transcription


class IntelligenceRepository(Protocol):
    async def create_or_get_run(
        self,
        *,
        run_id: str,
        user_id: str,
        transcription_id: str,
        output_type: IntelligenceOutputType,
        mode: str,
        source: IntelligenceRunSource,
        chat_id: str | None,
        idempotency_key: str | None,
        credits_estimated: int,
    ) -> IntelligenceRun: ...

    async def get_run(self, run_id: str) -> IntelligenceRun | None: ...

    async def get_run_for_output(
        self,
        *,
        user_id: str,
        transcription_id: str,
        output_type: IntelligenceOutputType,
        mode: str,
    ) -> IntelligenceRun | None: ...

    async def get_output_for_run(self, run_id: str) -> IntelligenceOutput | None: ...

    async def mark_processing(self, *, run_id: str) -> IntelligenceRun | None: ...

    async def complete_run(
        self,
        *,
        run_id: str,
        text: str,
        payload: dict[str, object],
    ) -> tuple[IntelligenceRun, IntelligenceOutput]: ...

    async def mark_failed(self, *, run_id: str, error_code: str, error_message: str) -> None: ...

    async def mark_billed(self, *, run_id: str, event_id: str, credits_charged: int) -> None: ...


class TranscriptionReader(Protocol):
    async def get_by_id(self, transcription_id: str) -> Transcription | None: ...


class IntelligenceQueuePublisher(Protocol):
    async def publish_intelligence_run(
        self,
        *,
        ai_run_id: str,
        transcription_id: str,
        user_id: str,
        output_type: IntelligenceOutputType,
        mode: str,
        trace_id: str,
    ) -> None: ...
