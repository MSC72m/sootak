from sootak.common.errors import ConflictError, ForbiddenError, NotFoundError
from sootak.common.ids import new_id
from sootak.modules.billing.application.entitlement_service import (
    EntitlementService,
    FeatureNotAvailableError,
)
from sootak.modules.billing.domain.entities import InsufficientCreditsError
from sootak.modules.billing.domain.enums import AIFeatureType
from sootak.modules.intelligence.application.contracts import (
    IntelligenceQueuePublisher,
    IntelligenceRepository,
    TranscriptionReader,
)
from sootak.modules.intelligence.application.schemas import (
    CreateSummaryResponse,
    CreateTasksResponse,
    CreateTranslationResponse,
    SummaryResultResponse,
    TasksResultResponse,
    TranslationResultResponse,
)
from sootak.modules.intelligence.domain.entities import IntelligenceRun
from sootak.modules.intelligence.domain.enums import (
    IntelligenceOutputType,
    IntelligenceRunSource,
    IntelligenceRunStatus,
    SummaryMode,
    TasksMode,
    TRANSLATION_LANGUAGES,
)
from sootak.modules.transcription.domain.enums import TranscriptionStatus


class IntelligenceServiceBase:
    def __init__(
        self,
        *,
        intelligence_repository: IntelligenceRepository,
        transcription_repository: TranscriptionReader,
        queue_publisher: IntelligenceQueuePublisher,
        entitlement_service: EntitlementService,
    ) -> None:
        self._intelligence_repository = intelligence_repository
        self._transcription_repository = transcription_repository
        self._queue_publisher = queue_publisher
        self._entitlement_service = entitlement_service

    async def _validate_transcript(
        self, *, user_id: str, transcription_id: str, feature_name: str = "process"
    ) -> None:
        transcription = await self._transcription_repository.get_by_id(transcription_id)
        if transcription is None:
            raise NotFoundError("transcription not found")
        if transcription.user_id != user_id:
            raise ForbiddenError("transcription does not belong to requester")
        if transcription.status != TranscriptionStatus.COMPLETED:
            raise ConflictError(f"transcription must be completed before {feature_name}")
        if not (transcription.raw_complete_text or "").strip():
            raise ConflictError("transcript text is empty")

    async def _check_entitlement(self, *, user_id: str, feature_type: AIFeatureType) -> int:
        try:
            entitlement = await self._entitlement_service.check_ai_feature_entitlement(
                user_id=user_id,
                feature_type=feature_type,
            )
        except FeatureNotAvailableError as exc:
            raise ForbiddenError(str(exc)) from exc
        except InsufficientCreditsError as exc:
            raise ConflictError(str(exc)) from exc
        return int(entitlement["required_credits"])

    async def _create_and_enqueue(
        self,
        *,
        user_id: str,
        transcription_id: str,
        output_type: IntelligenceOutputType,
        mode: str,
        source: IntelligenceRunSource,
        chat_id: str | None,
        idempotency_key: str | None,
        credits_estimated: int,
    ) -> IntelligenceRun:
        run = await self._intelligence_repository.create_or_get_run(
            run_id=new_id("air"),
            user_id=user_id,
            transcription_id=transcription_id,
            output_type=output_type,
            mode=mode,
            source=source,
            chat_id=chat_id,
            idempotency_key=idempotency_key,
            credits_estimated=credits_estimated,
        )
        if run.status == IntelligenceRunStatus.QUEUED:
            await self._queue_publisher.publish_intelligence_run(
                ai_run_id=run.id,
                transcription_id=transcription_id,
                user_id=user_id,
                output_type=output_type,
                mode=mode,
                trace_id=new_id("trc"),
            )
        return run

    async def _get_run_for_output(
        self,
        *,
        user_id: str,
        transcription_id: str,
        output_type: IntelligenceOutputType,
        mode: str,
        feature_name: str,
    ) -> tuple[IntelligenceRun, object]:
        transcription = await self._transcription_repository.get_by_id(transcription_id)
        if transcription is None:
            raise NotFoundError("transcription not found")
        if transcription.user_id != user_id:
            raise ForbiddenError("transcription does not belong to requester")

        run = await self._intelligence_repository.get_run_for_output(
            user_id=user_id,
            transcription_id=transcription_id,
            output_type=output_type,
            mode=mode,
        )
        if run is None:
            raise NotFoundError(f"{feature_name} not found")
        output = await self._intelligence_repository.get_output_for_run(run.id)
        return run, output


class SummaryService(IntelligenceServiceBase):
    async def create_summary(
        self,
        *,
        user_id: str,
        transcription_id: str,
        style: SummaryMode,
        source: IntelligenceRunSource,
        idempotency_key: str | None,
        chat_id: str | None = None,
    ) -> CreateSummaryResponse:
        await self._validate_transcript(
            user_id=user_id, transcription_id=transcription_id, feature_name="summary generation"
        )
        credits_estimated = await self._check_entitlement(
            user_id=user_id, feature_type=AIFeatureType.SUMMARY
        )
        run = await self._create_and_enqueue(
            user_id=user_id,
            transcription_id=transcription_id,
            output_type=IntelligenceOutputType.SUMMARY,
            mode=style.value,
            source=source,
            chat_id=chat_id,
            idempotency_key=idempotency_key,
            credits_estimated=credits_estimated,
        )
        return CreateSummaryResponse(
            ai_run_id=run.id,
            transcription_id=run.transcription_id,
            output_type="summary",
            style=SummaryMode(run.mode).value,
            status=run.status,
            result_url=f"/v1/transcriptions/{run.transcription_id}/summary?style={run.mode}",
        )

    async def get_summary(
        self,
        *,
        user_id: str,
        transcription_id: str,
        style: SummaryMode,
    ) -> SummaryResultResponse:
        run, output = await self._get_run_for_output(
            user_id=user_id,
            transcription_id=transcription_id,
            output_type=IntelligenceOutputType.SUMMARY,
            mode=style.value,
            feature_name="summary",
        )
        return SummaryResultResponse(
            ai_run_id=run.id,
            transcription_id=run.transcription_id,
            output_type="summary",
            style=SummaryMode(run.mode).value,
            status=run.status,
            text=output.text if output is not None else None,
            error_code=run.error_code,
            error_message=run.error_message,
            created_at=run.created_at,
            completed_at=run.completed_at,
        )


class TasksService(IntelligenceServiceBase):
    def __init__(
        self,
        *,
        intelligence_repository: IntelligenceRepository,
        transcription_repository: TranscriptionReader,
        queue_publisher: IntelligenceQueuePublisher,
        entitlement_service: EntitlementService,
    ) -> None:
        self._intelligence_repository = intelligence_repository
        self._transcription_repository = transcription_repository
        self._queue_publisher = queue_publisher
        self._entitlement_service = entitlement_service

    async def create_tasks(
        self,
        *,
        user_id: str,
        transcription_id: str,
        source: IntelligenceRunSource,
        idempotency_key: str | None,
        chat_id: str | None = None,
    ) -> CreateTasksResponse:
        transcription = await self._transcription_repository.get_by_id(transcription_id)
        if transcription is None:
            raise NotFoundError("transcription not found")
        if transcription.user_id != user_id:
            raise ForbiddenError("transcription does not belong to requester")
        if transcription.status != TranscriptionStatus.COMPLETED:
            raise ConflictError("transcription must be completed before task extraction")
        if not (transcription.raw_complete_text or "").strip():
            raise ConflictError("transcript text is empty")

        try:
            entitlement = await self._entitlement_service.check_ai_feature_entitlement(
                user_id=user_id,
                feature_type=AIFeatureType.TASKS,
            )
        except FeatureNotAvailableError as exc:
            raise ForbiddenError(str(exc)) from exc
        except InsufficientCreditsError as exc:
            raise ConflictError(str(exc)) from exc
        credits_estimated = int(entitlement["required_credits"])

        run = await self._intelligence_repository.create_or_get_run(
            run_id=new_id("air"),
            user_id=user_id,
            transcription_id=transcription_id,
            output_type=IntelligenceOutputType.TASKS,
            mode=TasksMode.DEFAULT.value,
            source=source,
            chat_id=chat_id,
            idempotency_key=idempotency_key,
            credits_estimated=credits_estimated,
        )
        if run.status == IntelligenceRunStatus.QUEUED:
            await self._queue_publisher.publish_intelligence_run(
                ai_run_id=run.id,
                transcription_id=transcription_id,
                user_id=user_id,
                output_type=IntelligenceOutputType.TASKS,
                mode=TasksMode.DEFAULT.value,
                trace_id=new_id("trc"),
            )

        return CreateTasksResponse(
            ai_run_id=run.id,
            transcription_id=run.transcription_id,
            output_type="tasks",
            mode="default",
            status=run.status,
            result_url=f"/v1/transcriptions/{run.transcription_id}/tasks",
        )

    async def get_tasks(
        self,
        *,
        user_id: str,
        transcription_id: str,
    ) -> TasksResultResponse:
        run, output = await self._get_run_for_output(
            user_id=user_id,
            transcription_id=transcription_id,
            output_type=IntelligenceOutputType.TASKS,
            mode=TasksMode.DEFAULT.value,
            feature_name="tasks",
        )
        tasks = None
        text = output.text if output is not None else None
        if output is not None:
            raw_tasks = output.payload.get("tasks")
            if isinstance(raw_tasks, list):
                tasks = [str(item) for item in raw_tasks]
        return TasksResultResponse(
            ai_run_id=run.id,
            transcription_id=run.transcription_id,
            output_type="tasks",
            mode="default",
            status=run.status,
            tasks=tasks,
            text=text,
            error_code=run.error_code,
            error_message=run.error_message,
            created_at=run.created_at,
            completed_at=run.completed_at,
        )


class TranslationService(IntelligenceServiceBase):
    async def create_translation(
        self,
        *,
        user_id: str,
        transcription_id: str,
        target_language: str,
        source: IntelligenceRunSource,
        idempotency_key: str | None,
        chat_id: str | None = None,
    ) -> CreateTranslationResponse:
        if target_language not in TRANSLATION_LANGUAGES:
            raise ConflictError(
                f"unsupported target language: {target_language}. "
                f"Supported: {', '.join(sorted(TRANSLATION_LANGUAGES.keys()))}"
            )
        await self._validate_transcript(
            user_id=user_id, transcription_id=transcription_id, feature_name="translation"
        )
        credits_estimated = await self._check_entitlement(
            user_id=user_id, feature_type=AIFeatureType.TRANSLATION
        )
        run = await self._create_and_enqueue(
            user_id=user_id,
            transcription_id=transcription_id,
            output_type=IntelligenceOutputType.TRANSLATION,
            mode=target_language,
            source=source,
            chat_id=chat_id,
            idempotency_key=idempotency_key,
            credits_estimated=credits_estimated,
        )
        return CreateTranslationResponse(
            ai_run_id=run.id,
            transcription_id=run.transcription_id,
            output_type="translation",
            target_language=run.mode,
            status=run.status,
            result_url=f"/v1/transcriptions/{run.transcription_id}/translation?target_language={run.mode}",
        )

    async def get_translation(
        self,
        *,
        user_id: str,
        transcription_id: str,
        target_language: str,
    ) -> TranslationResultResponse:
        run, output = await self._get_run_for_output(
            user_id=user_id,
            transcription_id=transcription_id,
            output_type=IntelligenceOutputType.TRANSLATION,
            mode=target_language,
            feature_name="translation",
        )
        return TranslationResultResponse(
            ai_run_id=run.id,
            transcription_id=run.transcription_id,
            output_type="translation",
            target_language=run.mode,
            status=run.status,
            text=output.text if output is not None else None,
            error_code=run.error_code,
            error_message=run.error_message,
            created_at=run.created_at,
            completed_at=run.completed_at,
        )



