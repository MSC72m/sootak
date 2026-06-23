from datetime import UTC, datetime
from functools import lru_cache
import logging
from typing import Any

from sootak.common.config import get_settings
from sootak.modules.billing.application.services import BillingService
from sootak.modules.clients.bale.service import BaleAdapterService
from sootak.modules.clients.bale.worker_services import (
    BaleDeliveryWorkerService,
    BaleMediaIngestWorkerService,
    BaleOrchestrateWorkerService,
)
from sootak.modules.clients.base.contracts import AdapterDeliveryPermanentError
from sootak.modules.intelligence.application.generators import SummaryGenerator, TasksGenerator, TranslationGenerator
from sootak.modules.intelligence.application.worker_services import IntelligenceRunWorkerService
from sootak.modules.intelligence.infrastructure.repositories import SqlAlchemyIntelligenceRepository
from sootak.modules.transcription.application.worker_services import (
    PrepareTranscriptionWorkerService,
    TranscribeChunkWorkerService,
)
from sootak.modules.transcription.domain.failures import FailureCause
from sootak.modules.transcription.infrastructure.repositories import (
    SqlAlchemyTranscriptionRepository,
)
from sootak.platform.container.providers import (
    get_ai_client,
    get_asr_adapter,
    get_asr_call_limiter,
    get_chunking,
    get_publisher,
    get_storage,
)
from sootak.platform.db.session import SessionFactory
from sootak.platform.metrics.store import get_metrics_store
from sootak.platform.queue.broker import broker
from sootak.platform.queue.contracts import (
    AdapterBaleDeliveryPayload,
    AdapterBaleMediaIngestPayload,
    AdapterBaleOrchestratePayload,
    ChunkPayload,
    IntelligenceRunPayload,
    MessageEnvelope,
    MessageType,
    PreparePayload,
)


settings = get_settings()
metrics_store = get_metrics_store()
logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _get_bale_adapter() -> BaleAdapterService:
    return BaleAdapterService()


async def _record_queue_lag(envelope: MessageEnvelope, *, queue_name: str) -> None:
    lag_ms = max(
        0.0,
        (datetime.now(tz=UTC) - envelope.occurred_at.astimezone(UTC)).total_seconds() * 1000.0,
    )
    await metrics_store.record(
        metric_name="queue_lag_ms",
        value=lag_ms,
        tags={"queue": queue_name, "message_type": envelope.type.value},
    )


@broker.task(task_name=MessageType.TRANSCRIPTION_PREPARE_V1)
async def transcription_prepare_task(message: dict[str, Any]) -> None:
    envelope = MessageEnvelope.model_validate(message)
    payload = PreparePayload.model_validate(envelope.payload)
    await _record_queue_lag(envelope, queue_name=settings.queue_name_prepare)

    async with SessionFactory() as session:
        repository = SqlAlchemyTranscriptionRepository(session)
        service = PrepareTranscriptionWorkerService(
            repository=repository,
            storage=get_storage(),
            chunking=get_chunking(),
            publisher=get_publisher(),
        )
        await service.handle(envelope, payload)


@broker.task(task_name=MessageType.TRANSCRIPTION_CHUNK_V1)
async def transcription_chunk_task(message: dict[str, Any]) -> None:
    envelope = MessageEnvelope.model_validate(message)
    payload = ChunkPayload.model_validate(envelope.payload)
    await _record_queue_lag(envelope, queue_name=settings.queue_name_chunk)

    async with SessionFactory() as session:
        repository = SqlAlchemyTranscriptionRepository(session)
        service = TranscribeChunkWorkerService(
            repository=repository,
            storage=get_storage(),
            asr_adapter=get_asr_adapter(),
            publisher=get_publisher(),
            asr_call_limiter=get_asr_call_limiter(),
        )
        await service.handle(envelope, payload)


@broker.task(task_name=MessageType.ADAPTER_BALE_ORCHESTRATE_V1)
async def adapter_bale_orchestrate_task(message: dict[str, Any]) -> None:
    envelope = MessageEnvelope.model_validate(message)
    payload = AdapterBaleOrchestratePayload.model_validate(envelope.payload)
    await _record_queue_lag(envelope, queue_name=settings.queue_name_adapter_bale_orchestrate)

    async with SessionFactory() as session:
        repository = SqlAlchemyTranscriptionRepository(session)
        service = BaleOrchestrateWorkerService(
            repository=repository,
            publisher=get_publisher(),
        )
        await service.handle(
            transcription_id=payload.transcription_id,
            chat_id=payload.chat_id,
            force=payload.force,
        )


@broker.task(task_name=MessageType.ADAPTER_BALE_DELIVERY_V1)
async def adapter_bale_delivery_task(message: dict[str, Any]) -> None:
    envelope = MessageEnvelope.model_validate(message)
    payload = AdapterBaleDeliveryPayload.model_validate(envelope.payload)
    await _record_queue_lag(envelope, queue_name=settings.queue_name_adapter_bale_delivery)
    service = BaleDeliveryWorkerService(adapter=_get_bale_adapter())
    try:
        await service.handle(
            chat_id=payload.chat_id,
            transcription_id=payload.transcription_id,
            stage=payload.stage,
            progress_percentage=payload.progress_percentage,
            chunk_total=payload.chunk_total,
            chunk_done=payload.chunk_done,
            chunk_failed=payload.chunk_failed,
            partial_preview=payload.partial_preview,
            updated_at_iso=payload.updated_at_iso,
            force=payload.force,
        )
    except AdapterDeliveryPermanentError as exc:
        async with SessionFactory() as session:
            repository = SqlAlchemyTranscriptionRepository(session)
            await repository.record_failure_info(
                transcription_id=payload.transcription_id,
                failure_cause=FailureCause.BALE_PERMANENT_REJECTION,
                failure_message=str(exc) or "bale delivery permanently rejected",
            )
        logger.info(
            "bale delivery skipped due to permanent remote rejection",
            extra={
                "chat_id": payload.chat_id,
                "transcription_id": payload.transcription_id,
                "stage": payload.stage.value,
                "error": str(exc),
            },
        )


@broker.task(task_name=MessageType.ADAPTER_BALE_MEDIA_INGEST_V1)
async def adapter_bale_media_ingest_task(message: dict[str, Any]) -> None:
    envelope = MessageEnvelope.model_validate(message)
    payload = AdapterBaleMediaIngestPayload.model_validate(envelope.payload)
    await _record_queue_lag(envelope, queue_name=settings.queue_name_adapter_bale_media_ingest)
    service = BaleMediaIngestWorkerService(adapter=_get_bale_adapter())
    await service.handle(
        chat_id=payload.chat_id,
        file_id=payload.file_id,
        filename=payload.filename,
        file_size_bytes=payload.file_size_bytes,
    )


@broker.task(task_name=MessageType.INTELLIGENCE_RUN_V1)
async def intelligence_run_task(message: dict[str, Any]) -> None:
    envelope = MessageEnvelope.model_validate(message)
    payload = IntelligenceRunPayload.model_validate(envelope.payload)
    await _record_queue_lag(envelope, queue_name=settings.queue_name_intelligence_run)

    async with SessionFactory() as session:
        ai_client = get_ai_client()
        service = IntelligenceRunWorkerService(
            intelligence_repository=SqlAlchemyIntelligenceRepository(session),
            transcription_repository=SqlAlchemyTranscriptionRepository(session),
            summary_generator=SummaryGenerator(ai_client=ai_client),
            tasks_generator=TasksGenerator(ai_client=ai_client),
            translation_generator=TranslationGenerator(ai_client=ai_client),
            billing_service=BillingService(session),
        )
        await service.handle(envelope, payload)
