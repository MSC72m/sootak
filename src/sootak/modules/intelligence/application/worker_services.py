import logging

from pydantic import ValidationError as PydanticValidationError

from sootak.common.ids import new_id
from sootak.modules.billing.application.services import BillingService
from sootak.modules.billing.domain.enums import DeductionReason
from sootak.modules.intelligence.application.contracts import (
    IntelligenceRepository,
    TranscriptionReader,
)
from sootak.modules.intelligence.application.generators import SummaryGenerator, TasksGenerator
from sootak.modules.intelligence.domain.enums import (
    IntelligenceOutputType,
    IntelligenceRunStatus,
    SummaryMode,
)
from sootak.modules.transcription.domain.enums import TranscriptionStatus
from sootak.platform.ai_client import (
    AiAPIError,
    AiConnectionError,
    AiRateLimitError,
    AiTimeoutError,
)
from sootak.platform.queue.contracts import IntelligenceRunPayload, MessageEnvelope


logger = logging.getLogger(__name__)


class IntelligenceRunWorkerService:
    def __init__(
        self,
        *,
        intelligence_repository: IntelligenceRepository,
        transcription_repository: TranscriptionReader,
        summary_generator: SummaryGenerator,
        tasks_generator: TasksGenerator,
        billing_service: BillingService,
    ) -> None:
        self._intelligence_repository = intelligence_repository
        self._transcription_repository = transcription_repository
        self._summary_generator = summary_generator
        self._tasks_generator = tasks_generator
        self._billing_service = billing_service

    async def handle(self, envelope: MessageEnvelope, payload: IntelligenceRunPayload) -> None:
        run = await self._intelligence_repository.get_run(payload.ai_run_id)
        if run is None:
            logger.warning(
                "intelligence run message referenced missing run",
                extra={"trace_id": envelope.trace_id, "ai_run_id": payload.ai_run_id},
            )
            return
        if run.status == IntelligenceRunStatus.COMPLETED:
            return

        run = await self._intelligence_repository.mark_processing(run_id=run.id)
        if run is None or run.status == IntelligenceRunStatus.COMPLETED:
            return

        try:
            text, model_payload = await self._generate(run_id=run.id, payload=payload)
            completed_run, _output = await self._intelligence_repository.complete_run(
                run_id=run.id,
                text=text,
                payload=model_payload,
            )
            await self._bill_completed_run(completed_run.id)
        except (AiTimeoutError, AiConnectionError, AiRateLimitError, AiAPIError) as exc:
            await self._intelligence_repository.mark_failed(
                run_id=run.id,
                error_code="provider_error",
                error_message=str(exc) or exc.__class__.__name__,
            )
        except (PydanticValidationError, ValueError) as exc:
            await self._intelligence_repository.mark_failed(
                run_id=run.id,
                error_code="invalid_model_output",
                error_message=str(exc) or exc.__class__.__name__,
            )

    async def _generate(
        self,
        *,
        run_id: str,
        payload: IntelligenceRunPayload,
    ) -> tuple[str, dict[str, object]]:
        transcription = await self._transcription_repository.get_by_id(payload.transcription_id)
        if transcription is None:
            raise ValueError("transcription not found")
        if transcription.user_id != payload.user_id:
            raise ValueError("transcription ownership mismatch")
        if transcription.status != TranscriptionStatus.COMPLETED:
            raise ValueError("transcription is not completed")
        transcript = (transcription.raw_complete_text or "").strip()
        if not transcript:
            raise ValueError("transcript text is empty")

        if payload.output_type == IntelligenceOutputType.SUMMARY:
            output = await self._summary_generator.generate(
                transcript=transcript,
                mode=SummaryMode(payload.mode),
            )
            return output.text.strip(), {
                "schema_version": 1,
                "output_type": payload.output_type.value,
                "mode": payload.mode,
                "run_id": run_id,
            }
        if payload.output_type == IntelligenceOutputType.TASKS:
            output = await self._tasks_generator.generate(transcript=transcript)
            text = "\n".join(f"- {task}" for task in output.tasks)
            return text, {
                "schema_version": 1,
                "output_type": payload.output_type.value,
                "mode": payload.mode,
                "run_id": run_id,
                "tasks": output.tasks,
            }
        raise ValueError(f"unsupported intelligence output type: {payload.output_type}")

    async def _bill_completed_run(self, run_id: str) -> None:
        run = await self._intelligence_repository.get_run(run_id)
        if run is None or run.billed_at is not None or run.credits_estimated <= 0:
            return
        event_id = new_id("evt")
        await self._billing_service.deduct_credits(
            user_id=run.user_id,
            amount=run.credits_estimated,
            reason=DeductionReason.AI_FEATURE,
            idempotency_key=f"ai_feature:{run.output_type.value}:{run.id}",
            reference_id=run.id,
            metadata={
                "event_id": event_id,
                "feature_type": run.output_type.value,
                "transcription_id": run.transcription_id,
                "ai_run_id": run.id,
                "mode": run.mode,
            },
        )
        await self._intelligence_repository.mark_billed(
            run_id=run.id,
            event_id=event_id,
            credits_charged=run.credits_estimated,
        )
