import logging
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError as PydanticValidationError


if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

from sootak.common.ids import new_id
from sootak.modules.billing.application.services import BillingService
from sootak.modules.billing.domain.entities import InsufficientCreditsError
from sootak.modules.billing.domain.enums import DeductionReason
from sootak.modules.intelligence.application.contracts import (
    IntelligenceRepository,
    TranscriptionReader,
)
from sootak.modules.intelligence.application.generators import (
    ChaptersGenerator,
    SummaryGenerator,
    TasksGenerator,
    TranslationGenerator,
)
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
        summary_generator: SummaryGenerator | None = None,
        tasks_generator: TasksGenerator | None = None,
        translation_generator: TranslationGenerator | None = None,
        chapters_generator: ChaptersGenerator | None = None,
        billing_service: BillingService,
    ) -> None:
        self._intelligence_repository = intelligence_repository
        self._transcription_repository = transcription_repository
        self._summary_generator = summary_generator
        self._tasks_generator = tasks_generator
        self._translation_generator = translation_generator
        self._chapters_generator = chapters_generator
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

        reservation_id = f"ai_feature:{run.output_type.value}:{run.id}"
        reserved = False
        try:
            # Pre-paid model (Req 8.4 / BUG-06): reserve credits BEFORE invoking
            # the LLM so provider cost is never incurred without billable credits.
            # Insufficient credits fail the run up-front — no post-paid loss.
            if run.credits_estimated > 0:
                try:
                    await self._billing_service.reserve(
                        user_id=run.user_id,
                        reservation_id=reservation_id,
                        amount=run.credits_estimated,
                        reference_id=run.id,
                    )
                    reserved = True
                except InsufficientCreditsError as exc:
                    await self._intelligence_repository.mark_failed(
                        run_id=run.id,
                        error_code="insufficient_credits",
                        error_message=str(exc),
                    )
                    return

            text, model_payload = await self._generate(run_id=run.id, payload=payload)
            completed_run, _output = await self._intelligence_repository.complete_run(
                run_id=run.id,
                text=text,
                payload=model_payload,
            )
            await self._settle_completed_run(completed_run.id, reservation_id)
        except (AiTimeoutError, AiConnectionError, AiRateLimitError, AiAPIError) as exc:
            if reserved:
                # Release the hold so failed provider calls never charge the user.
                await self._billing_service.release(reservation_id)
            await self._intelligence_repository.mark_failed(
                run_id=run.id,
                error_code="provider_error",
                error_message=str(exc) or exc.__class__.__name__,
            )
        except (PydanticValidationError, ValueError) as exc:
            if reserved:
                await self._billing_service.release(reservation_id)
            await self._intelligence_repository.mark_failed(
                run_id=run.id,
                error_code="invalid_model_output",
                error_message=str(exc) or exc.__class__.__name__,
            )
        except Exception as exc:
            # Catch-all: an unexpected bug (DB hiccup, KeyError, ...) previously
            # left the run stuck in PROCESSING forever with the user's credits
            # HELD — no retry path, no sweeper.
            logger.exception("intelligence run crashed: run_id=%s", run.id)
            if reserved:
                try:
                    await self._billing_service.release(reservation_id)
                except Exception:
                    logger.exception(
                        "failed to release reservation after crash: %s", reservation_id
                    )
            try:
                await self._intelligence_repository.mark_failed(
                    run_id=run.id,
                    error_code="internal_error",
                    error_message=str(exc) or exc.__class__.__name__,
                )
            except Exception:
                logger.exception("failed to mark crashed run failed: %s", run.id)
            raise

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

        async def _summary() -> tuple[str, dict[str, object]]:
            if self._summary_generator is None:
                raise ValueError("summary generator not configured")
            output = await self._summary_generator.generate(transcript=transcript, mode=SummaryMode(payload.mode))
            return output.text.strip(), {}

        async def _tasks() -> tuple[str, dict[str, object]]:
            if self._tasks_generator is None:
                raise ValueError("tasks generator not configured")
            output = await self._tasks_generator.generate(transcript=transcript)
            flat, structured = TasksGenerator.tasks_from_output(output)
            text = "\n".join(f"- {task}" for task in flat)
            return text, {"tasks": flat, "structured_tasks": structured}

        async def _translation() -> tuple[str, dict[str, object]]:
            if self._translation_generator is None:
                raise ValueError("translation generator not configured")
            # Pass the human language name, not the bare code: «Translate into
            # tr» is ambiguous garbage-in for the model.
            from sootak.modules.intelligence import TRANSLATION_LANGUAGES

            output = await self._translation_generator.generate(
                transcript=transcript,
                target_language=payload.mode,
                target_language_name=TRANSLATION_LANGUAGES.get(payload.mode, payload.mode),
            )
            return output.text.strip(), {}

        async def _chapters() -> tuple[str, dict[str, object]]:
            if self._chapters_generator is None:
                raise ValueError("chapters generator not configured")
            output = await self._chapters_generator.generate(transcript=transcript)
            structured = ChaptersGenerator.chapters_from_output(output)
            text = "\n\n".join(
                f"## {chapter['title']}\n{chapter['content']}" for chapter in structured
            )
            return text, {"chapters": structured}

        _HANDLERS: dict[IntelligenceOutputType, Callable[[], Awaitable[tuple[str, dict[str, Any]]]]] = {
            IntelligenceOutputType.SUMMARY: _summary,
            IntelligenceOutputType.TASKS: _tasks,
            IntelligenceOutputType.TRANSLATION: _translation,
            IntelligenceOutputType.CHAPTERS: _chapters,
        }
        handler = _HANDLERS.get(payload.output_type)
        if handler is None:
            raise ValueError(f"unsupported intelligence output type: {payload.output_type}")
        text, extra_meta = await handler()

        metadata: dict[str, Any] = {
            "schema_version": 2,
            "output_type": payload.output_type.value,
            "mode": payload.mode,
            "run_id": run_id,
        }
        metadata.update(extra_meta)
        return text, metadata

    async def _settle_completed_run(self, run_id: str, reservation_id: str) -> None:
        """Settle the reservation for a completed AI run (deduct actual, release rest)."""
        run = await self._intelligence_repository.get_run(run_id)
        if run is None or run.billed_at is not None or run.credits_estimated <= 0:
            return
        event_id = new_id("evt")
        # Build cost metadata for usage-cost ledger
        cost_metadata = {
            "feature_type": f"ai_{run.output_type.value}",
            "provider": "openai",
            "model": "gpt-4o-mini",  # Default; actual model depends on config
            "reference_id": run.id,
            "credits_charged": run.credits_estimated,
        }
        try:
            await self._billing_service.settle(
                reservation_id=reservation_id,
                actual_amount=run.credits_estimated,
                reason=DeductionReason.AI_FEATURE,
                cost_metadata=cost_metadata,
            )
            await self._intelligence_repository.mark_billed(
                run_id=run.id,
                event_id=event_id,
                credits_charged=run.credits_estimated,
            )
        except Exception as exc:
            logger.error(f"Failed to settle AI run {run.id}: {exc}")
