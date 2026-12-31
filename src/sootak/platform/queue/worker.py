from __future__ import annotations

from datetime import UTC, datetime
from functools import lru_cache
import logging
from typing import TYPE_CHECKING, Any


if TYPE_CHECKING:
    from sootak.modules.transcription.application.contracts import TranscriptionBillingPort

from sootak.common.config import get_settings
from sootak.modules.billing.workers.notification_worker import handle_notification_message
from sootak.modules.billing.workers.scheduled_jobs import (
    run_cleanup_expired_tokens_job,
    run_expire_credits_job,
    run_expire_subscriptions_job,
    run_reconcile_pending_payments_job,
    run_send_expiration_warnings_job,
)
from sootak.modules.clients.bale.service import BaleAdapterService
from sootak.modules.clients.bale.worker_services import (
    BaleDeliveryWorkerService,
    BaleMediaIngestWorkerService,
    BaleOrchestrateWorkerService,
)
from sootak.modules.clients.base.contracts import AdapterDeliveryPermanentError
from sootak.modules.clients.base.publisher import PlatformQueuePublisher
from sootak.modules.clients.telegram.service import TelegramAdapterService
from sootak.modules.clients.telegram.worker_services import (
    TelegramDeliveryWorkerService,
    TelegramMediaIngestWorkerService,
    TelegramOrchestrateWorkerService,
)
from sootak.modules.intelligence.application.generators import (
    ChaptersGenerator,
    SummaryGenerator,
    TasksGenerator,
    TranslationGenerator,
)
from sootak.modules.intelligence.application.worker_services import IntelligenceRunWorkerService
from sootak.modules.intelligence.infrastructure.repositories import SqlAlchemyIntelligenceRepository
from sootak.modules.transcription.application.cleanup_worker import CleanupWorkerService
from sootak.modules.transcription.application.worker_services import (
    PrepareTranscriptionWorkerService,
    TranscribeChunkWorkerService,
)
from sootak.modules.transcription.domain.failures import FailureCause
from sootak.modules.transcription.infrastructure.billing_adapter import (
    NoopTranscriptionBilling,
    TranscriptionBillingAdapter,
)
from sootak.modules.transcription.infrastructure.repositories import (
    SqlAlchemyTranscriptionRepository,
)
from sootak.platform.container.billing_adapters import (
    billing_clock,
    billing_config,
    billing_identity,
    build_billing_service,
    build_usage_cost_repository,
)
from sootak.platform.container.providers import (
    get_ai_client,
    get_asr_adapter,
    get_asr_call_limiter,
    get_billing_event_publisher,
    get_billing_notifier,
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
    AdapterTelegramDeliveryPayload,
    AdapterTelegramMediaIngestPayload,
    AdapterTelegramOrchestratePayload,
    ChunkPayload,
    CleanupPayload,
    IntelligenceRunPayload,
    MessageEnvelope,
    MessageType,
    PreparePayload,
)
from sootak.platform.text import TranscriptSectioner, build_token_counter


settings = get_settings()
metrics_store = get_metrics_store()
logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _get_bale_adapter() -> BaleAdapterService:
    return BaleAdapterService()


@lru_cache(maxsize=1)
def _get_telegram_adapter() -> TelegramAdapterService:
    return TelegramAdapterService()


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


@broker.task(
    task_name=MessageType.TRANSCRIPTION_PREPARE_V1,
    retry_on_error=True,
    max_retries=settings.task_retry_prepare_max,
)
async def transcription_prepare_task(message: dict[str, Any]) -> None:
    envelope = MessageEnvelope.model_validate(message)
    payload = PreparePayload.model_validate(envelope.payload)
    await _record_queue_lag(envelope, queue_name=settings.queue_name_prepare)

    async with SessionFactory() as session:
        repository = SqlAlchemyTranscriptionRepository(session)
        if settings.billing_enabled:
            billing: TranscriptionBillingPort = TranscriptionBillingAdapter(
                build_billing_service(
                    session, event_publisher=get_billing_event_publisher()
                ),
                cost_per_minute=settings.billing_transcription_cost_per_minute,
            )
        else:
            billing = NoopTranscriptionBilling()
        service = PrepareTranscriptionWorkerService(
            repository=repository,
            storage=get_storage(),
            chunking=get_chunking(),
            publisher=get_publisher(),
            billing=billing,
        )
        await service.handle(envelope, payload)


@broker.task(
    task_name=MessageType.TRANSCRIPTION_CHUNK_V2,
    retry_on_error=True,
    max_retries=settings.task_retry_chunk_max,
)
async def transcription_chunk_task(message: dict[str, Any]) -> None:
    envelope = MessageEnvelope.model_validate(message)
    payload = ChunkPayload.model_validate(envelope.payload)
    await _record_queue_lag(envelope, queue_name=settings.queue_name_chunk)

    async with SessionFactory() as session:
        repository = SqlAlchemyTranscriptionRepository(session)
        if settings.billing_enabled:
            billing: TranscriptionBillingPort = TranscriptionBillingAdapter(
                build_billing_service(
                    session, event_publisher=get_billing_event_publisher()
                ),
                cost_per_minute=settings.billing_transcription_cost_per_minute,
            )
        else:
            billing = NoopTranscriptionBilling()
        service = TranscribeChunkWorkerService(
            repository=repository,
            storage=get_storage(),
            asr_adapter=get_asr_adapter(),
            publisher=get_publisher(),
            asr_call_limiter=get_asr_call_limiter(),
            billing=billing,
        )
        await service.handle(envelope, payload)


@broker.task(
    task_name=MessageType.TRANSCRIPTION_CLEANUP_V1,
    retry_on_error=True,
    max_retries=settings.task_retry_cleanup_max,
)
async def transcription_cleanup_task(message: dict[str, Any]) -> None:
    envelope = MessageEnvelope.model_validate(message)
    payload = CleanupPayload.model_validate(envelope.payload)
    await _record_queue_lag(envelope, queue_name=settings.queue_name_cleanup)

    async with SessionFactory() as session:
        repository = SqlAlchemyTranscriptionRepository(session)
        service = CleanupWorkerService(repository=repository)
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
            publisher=PlatformQueuePublisher.from_legacy("bale", get_publisher()),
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


@broker.task(task_name=MessageType.ADAPTER_TELEGRAM_ORCHESTRATE_V1)
async def adapter_telegram_orchestrate_task(message: dict[str, Any]) -> None:
    envelope = MessageEnvelope.model_validate(message)
    payload = AdapterTelegramOrchestratePayload.model_validate(envelope.payload)
    await _record_queue_lag(
        envelope, queue_name=settings.queue_name_adapter_telegram_orchestrate
    )
    async with SessionFactory() as session:
        repository = SqlAlchemyTranscriptionRepository(session)
        service = TelegramOrchestrateWorkerService(
            repository=repository,
            publisher=PlatformQueuePublisher.from_legacy("telegram", get_publisher()),
        )
        await service.handle(
            transcription_id=payload.transcription_id,
            chat_id=payload.chat_id,
            force=payload.force,
        )


@broker.task(task_name=MessageType.ADAPTER_TELEGRAM_DELIVERY_V1)
async def adapter_telegram_delivery_task(message: dict[str, Any]) -> None:
    envelope = MessageEnvelope.model_validate(message)
    payload = AdapterTelegramDeliveryPayload.model_validate(envelope.payload)
    await _record_queue_lag(
        envelope, queue_name=settings.queue_name_adapter_telegram_delivery
    )
    service = TelegramDeliveryWorkerService(adapter=_get_telegram_adapter())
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
                failure_message=str(exc) or "telegram delivery permanently rejected",
            )
        logger.info(
            "telegram delivery skipped due to permanent remote rejection",
            extra={
                "chat_id": payload.chat_id,
                "transcription_id": payload.transcription_id,
                "stage": payload.stage.value,
                "error": str(exc),
            },
        )


@broker.task(task_name=MessageType.ADAPTER_TELEGRAM_MEDIA_INGEST_V1)
async def adapter_telegram_media_ingest_task(message: dict[str, Any]) -> None:
    envelope = MessageEnvelope.model_validate(message)
    payload = AdapterTelegramMediaIngestPayload.model_validate(envelope.payload)
    await _record_queue_lag(
        envelope, queue_name=settings.queue_name_adapter_telegram_media_ingest
    )
    service = TelegramMediaIngestWorkerService(adapter=_get_telegram_adapter())
    await service.handle(
        chat_id=payload.chat_id,
        file_id=payload.file_id,
        filename=payload.filename,
        file_size_bytes=payload.file_size_bytes,
    )


@broker.task(
    task_name=MessageType.INTELLIGENCE_RUN_V1,
    retry_on_error=True,
    max_retries=settings.task_retry_chunk_max,
)
async def intelligence_run_task(message: dict[str, Any]) -> None:
    envelope = MessageEnvelope.model_validate(message)
    payload = IntelligenceRunPayload.model_validate(envelope.payload)
    await _record_queue_lag(envelope, queue_name=settings.queue_name_intelligence_run)

    async with SessionFactory() as session:
        ai_client = get_ai_client()
        # Shared sectioner for long-audio safety across all intelligence features.
        sectioner = TranscriptSectioner(
            token_counter=build_token_counter(),
            max_tokens=settings.text_section_max_tokens,
            overlap_tokens=settings.text_section_overlap_tokens,
        )
        service = IntelligenceRunWorkerService(
            intelligence_repository=SqlAlchemyIntelligenceRepository(session),
            transcription_repository=SqlAlchemyTranscriptionRepository(session),
            summary_generator=SummaryGenerator(ai_client=ai_client, sectioner=sectioner),
            tasks_generator=TasksGenerator(ai_client=ai_client, sectioner=sectioner),
            translation_generator=TranslationGenerator(ai_client=ai_client, sectioner=sectioner),
            chapters_generator=ChaptersGenerator(ai_client=ai_client, sectioner=sectioner),
            billing_service=build_billing_service(
                session,
                usage_cost_recorder=build_usage_cost_repository(session),
                event_publisher=get_billing_event_publisher(),
            ),
        )
        await service.handle(envelope, payload)


# --------------------------------------------------------------------------- #
# Billing notification delivery
#
# Consumes the ``billing.notification.v1`` queue (fed by the composition-root
# EventPublisher when a ``LowBalanceDetected`` event is published during a
# deduction/settlement) and delivers the user-facing message through the
# injected NotifierPort. Billing never imports the Bale transport directly;
# the concrete notifier is wired in the composition root (Task 9 / Req 5).
# --------------------------------------------------------------------------- #
@broker.task(
    task_name="billing.notification.v1",
    retry_on_error=True,
    max_retries=settings.billing_worker_retry_max,
)
async def billing_notification_task(message: dict[str, Any]) -> dict[str, Any]:
    """Deliver a queued billing notification via the injected NotifierPort."""
    from sootak.platform.container.billing_adapters import billing_notification_cooldown

    return await handle_notification_message(
        message,
        notifier=get_billing_notifier(),
        config=billing_config(),
        identity=billing_identity(),
        cooldown_port=billing_notification_cooldown(),
    )


# --------------------------------------------------------------------------- #
# Scheduled (cron) tasks
#
# Registered on the shared broker so the worker process can execute them and
# the Taskiq scheduler (``sootak.platform.queue.scheduler:scheduler``) can
# enqueue them on a cron. The ``schedule`` label is read by
# ``LabelScheduleSource``. Task 8 wired the FIFO credit-expiration job
# (Task 8 / Req 3); Task 22 completes the wiring for the remaining maintenance
# jobs (subscription expiry, expiration warnings, auth-token cleanup — audit G1).
# --------------------------------------------------------------------------- #
@broker.task(
    task_name="billing.expire_credits",
    queue_name=settings.queue_name_maintenance,
    schedule=[{"cron": settings.billing_expire_credits_cron}],
)
async def scheduled_expire_credits_task() -> dict[str, Any]:
    """Cron entry point: expire past-due FIFO buckets and reconcile balances."""
    return await run_expire_credits_job(billing_clock())


@broker.task(
    task_name="billing.expire_subscriptions",
    queue_name=settings.queue_name_maintenance,
    schedule=[{"cron": settings.billing_expire_subscriptions_cron}],
)
async def scheduled_expire_subscriptions_task() -> dict[str, Any]:
    """Cron entry point: move expired subscriptions to grace/expired (audit G1)."""
    return await run_expire_subscriptions_job()


@broker.task(
    task_name="billing.expiration_warnings",
    queue_name=settings.queue_name_maintenance,
    schedule=[{"cron": settings.billing_expiration_warnings_cron}],
)
async def scheduled_send_expiration_warnings_task() -> dict[str, Any]:
    """Cron entry point: emit warnings for credits expiring soon (audit G1)."""
    return await run_send_expiration_warnings_job()


@broker.task(
    task_name="auth.cleanup_expired_tokens",
    queue_name=settings.queue_name_maintenance,
    schedule=[{"cron": settings.auth_token_cleanup_cron}],
)
async def scheduled_cleanup_expired_tokens_task() -> dict[str, Any]:
    """Cron entry point: prune expired auth tokens (audit A5/G1)."""
    return await run_cleanup_expired_tokens_job()


@broker.task(
    task_name="billing.reconcile_pending_payments",
    queue_name=settings.queue_name_maintenance,
    schedule=[{"cron": settings.billing_reconcile_pending_cron}],
)
async def scheduled_reconcile_pending_payments_task() -> dict[str, Any]:
    """Cron entry point: resolve hanging INITIATED/PENDING payments.

    Runs every ~5 minutes so an abandoned checkout or a missed gateway callback
    never leaves money in limbo: a genuinely-paid Zarinpal authority is
    completed+credited exactly once, and anything else is failed (Zarinpal
    auto-refunds unverified authorities; a pending Bale-wallet payment was never
    charged).
    """
    return await run_reconcile_pending_payments_job()
