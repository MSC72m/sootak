import logging

from pydantic import ValidationError as PydanticValidationError

from sootak.common.ids import new_id
from sootak.modules.billing.domain.entities import InsufficientCreditsError
from sootak.modules.billing.domain.enums import DeductionReason
from sootak.modules.intelligence.application.contracts import (
    IntelligenceBillingPort,
    IntelligenceRepository,
    TranscriptionReader,
)
from sootak.modules.intelligence.application.generators import (
    ChaptersGenerator,
    SummaryGenerator,
    TasksGenerator,
    TranslationGenerator,
)
from sootak.modules.intelligence.domain.entities import IntelligenceRun
from sootak.modules.intelligence.domain.enums import (
    TRANSLATION_LANGUAGES,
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
        billing_service: IntelligenceBillingPort,
    ) -> None:
        self._intelligence_repository = intelligence_repository
        self._transcription_repository = transcription_repository
        self._summary_generator = summary_generator
        self._tasks_generator = tasks_generator
        self._translation_generator = translation_generator
        self._chapters_generator = chapters_generator
        self._billing_service = billing_service

    async def _load_processing_run(
        self, envelope: MessageEnvelope, payload: IntelligenceRunPayload
    ) -> IntelligenceRun | None:
        """Fetch the run and claim it for processing (``None`` = caller returns)."""
        run = await self._intelligence_repository.get_run(payload.ai_run_id)
        if run is None:
            logger.warning(
                "intelligence run message referenced missing run",
                extra={"trace_id": envelope.trace_id, "ai_run_id": payload.ai_run_id},
            )
            return None
        if run.status == IntelligenceRunStatus.COMPLETED:
            return None
        run = await self._intelligence_repository.mark_processing(run_id=run.id)
        if run is None or run.status == IntelligenceRunStatus.COMPLETED:
            return None
        return run

    async def _reserve_or_fail(
        self, run: IntelligenceRun, reservation_id: str
    ) -> tuple[bool, bool]:
        """Reserve estimated credits. Returns ``(proceed, reserved)``.

        ``proceed`` is False when insufficient credits already marked the run
        failed (caller returns immediately).
        """
        if run.credits_estimated <= 0:
            return True, False
        try:
            await self._billing_service.reserve(
                user_id=run.user_id,
                reservation_id=reservation_id,
                amount=run.credits_estimated,
                reference_id=run.id,
            )
        except InsufficientCreditsError as exc:
            await self._intelligence_repository.mark_failed(
                run_id=run.id,
                error_code="insufficient_credits",
                error_message=str(exc),
            )
            return False, False
        return True, True

    async def _release_reservation(
        self, reservation_id: str, reserved: bool, *, suppress_errors: bool = False
    ) -> None:
        if not reserved:
            return
        if suppress_errors:
            try:
                await self._billing_service.release(reservation_id)
            except Exception:
                logger.exception("failed to release reservation after crash: %s", reservation_id)
        else:
            await self._billing_service.release(reservation_id)

    async def _mark_run_failed(self, run_id: str, error_code: str, exc: Exception) -> None:
        await self._intelligence_repository.mark_failed(
            run_id=run_id,
            error_code=error_code,
            error_message=str(exc) or exc.__class__.__name__,
        )

    async def handle(self, envelope: MessageEnvelope, payload: IntelligenceRunPayload) -> None:
        run = await self._load_processing_run(envelope, payload)
        if run is None:
            return
        reservation_id = f"ai_feature:{run.output_type.value}:{run.id}"
        # Pre-paid model (Req 8.4 / BUG-06): reserve credits BEFORE invoking
        # the LLM so provider cost is never incurred without billable credits.
        # Insufficient credits fail the run up-front — no post-paid loss.
        proceed, reserved = await self._reserve_or_fail(run, reservation_id)
        if not proceed:
            return
        try:
            text, model_payload = await self._generate(run_id=run.id, payload=payload)
            completed_run, _output = await self._intelligence_repository.complete_run(
                run_id=run.id,
                text=text,
                payload=model_payload,
            )
            await self._settle_completed_run(completed_run.id, reservation_id)
        except (AiTimeoutError, AiConnectionError, AiRateLimitError, AiAPIError) as exc:
            # Release the hold so failed provider calls never charge the user.
            await self._release_reservation(reservation_id, reserved)
            await self._mark_run_failed(run.id, "provider_error", exc)
        except (PydanticValidationError, ValueError) as exc:
            await self._release_reservation(reservation_id, reserved)
            await self._mark_run_failed(run.id, "invalid_model_output", exc)
        except Exception as exc:
            # Catch-all: an unexpected bug (DB hiccup, KeyError, ...) previously
            # left the run stuck in PROCESSING forever with the user's credits
            # HELD — no retry path, no sweeper.
            logger.exception("intelligence run crashed: run_id=%s", run.id)
            await self._release_reservation(reservation_id, reserved, suppress_errors=True)
            try:
                await self._mark_run_failed(run.id, "internal_error", exc)
            except Exception:
                logger.exception("failed to mark crashed run failed: %s", run.id)
            raise

    async def _load_completed_transcript(self, payload: IntelligenceRunPayload) -> str:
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
        return transcript

    async def _gen_summary(
        self, transcript: str, payload: IntelligenceRunPayload
    ) -> tuple[str, dict[str, object]]:
        if self._summary_generator is None:
            raise ValueError("summary generator not configured")
        output = await self._summary_generator.generate(
            transcript=transcript, mode=SummaryMode(payload.mode)
        )
        return output.text.strip(), {}

    async def _gen_tasks(
        self, transcript: str, _payload: IntelligenceRunPayload
    ) -> tuple[str, dict[str, object]]:
        if self._tasks_generator is None:
            raise ValueError("tasks generator not configured")
        output = await self._tasks_generator.generate(transcript=transcript)
        flat, structured = TasksGenerator.tasks_from_output(output)
        text = "\n".join(f"- {task}" for task in flat)
        return text, {"tasks": flat, "structured_tasks": structured}

    async def _gen_translation(
        self, transcript: str, payload: IntelligenceRunPayload
    ) -> tuple[str, dict[str, object]]:
        if self._translation_generator is None:
            raise ValueError("translation generator not configured")
        # Pass the human language name, not the bare code: «Translate into
        # tr» is ambiguous garbage-in for the model.
        output = await self._translation_generator.generate(
            transcript=transcript,
            target_language=payload.mode,
            target_language_name=TRANSLATION_LANGUAGES.get(payload.mode, payload.mode),
        )
        return output.text.strip(), {}

    async def _gen_chapters(
        self, transcript: str, _payload: IntelligenceRunPayload
    ) -> tuple[str, dict[str, object]]:
        if self._chapters_generator is None:
            raise ValueError("chapters generator not configured")
        output = await self._chapters_generator.generate(transcript=transcript)
        structured = ChaptersGenerator.chapters_from_output(output)
        text = "\n\n".join(f"## {chapter['title']}\n{chapter['content']}" for chapter in structured)
        return text, {"chapters": structured}

    async def _generate(
        self,
        *,
        run_id: str,
        payload: IntelligenceRunPayload,
    ) -> tuple[str, dict[str, object]]:
        transcript = await self._load_completed_transcript(payload)
        handlers = {
            IntelligenceOutputType.SUMMARY: self._gen_summary,
            IntelligenceOutputType.TASKS: self._gen_tasks,
            IntelligenceOutputType.TRANSLATION: self._gen_translation,
            IntelligenceOutputType.CHAPTERS: self._gen_chapters,
        }
        handler = handlers.get(payload.output_type)
        if handler is None:
            raise ValueError(f"unsupported intelligence output type: {payload.output_type}")
        text, extra_meta = await handler(transcript, payload)
        metadata: dict[str, object] = {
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
