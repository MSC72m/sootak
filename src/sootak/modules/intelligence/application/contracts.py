from typing import Any, Protocol

from sootak.modules.billing.domain.enums import AIFeatureType, DeductionReason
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


class IntelligenceBillingPort(Protocol):
    """Billing operations the intelligence worker needs (consumer-owned port).

    Mirrors the subset of billing's application service used for AI features;
    the concrete BillingService satisfies it structurally.
    """

    async def reserve(
        self,
        user_id: str,
        reservation_id: str,
        amount: int,
        reference_id: str | None = None,
    ) -> dict[str, Any]: ...

    async def release(self, reservation_id: str) -> dict[str, Any]: ...

    async def settle(
        self,
        reservation_id: str,
        actual_amount: int,
        reason: DeductionReason = DeductionReason.TRANSCRIPTION,
        *,
        cost_metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]: ...


class IntelligenceEntitlementPort(Protocol):
    """Entitlement check the intelligence services need (consumer-owned port)."""

    async def check_ai_feature_entitlement(
        self, *, user_id: str, feature_type: AIFeatureType
    ) -> dict[str, Any]: ...
