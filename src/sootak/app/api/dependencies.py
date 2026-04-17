from functools import lru_cache

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.modules.transcription.application.services import TranscriptionService
from sootak.modules.transcription.application.upload_service import UploadService
from sootak.modules.transcription.infrastructure.repositories import (
    SqlAlchemyTranscriptionRepository,
)
from sootak.platform.asr.call_limiter import AsrLimitConfigProvider
from sootak.platform.db.session import get_db_session
from sootak.platform.metrics.store import DbMetricsStore
from sootak.platform.metrics.store import get_metrics_store
from sootak.platform.queue.publisher import QueuePublisher
from sootak.platform.storage.s3 import S3Storage


@lru_cache(maxsize=1)
def get_queue_publisher() -> QueuePublisher:
    return QueuePublisher()


@lru_cache(maxsize=1)
def get_s3_storage() -> S3Storage:
    return S3Storage()


@lru_cache(maxsize=1)
def get_asr_limit_provider() -> AsrLimitConfigProvider:
    return AsrLimitConfigProvider()


def get_db_metrics_store() -> DbMetricsStore:
    return get_metrics_store()


def get_transcription_service(
    session: AsyncSession = Depends(get_db_session),
    queue_publisher: QueuePublisher = Depends(get_queue_publisher),
) -> TranscriptionService:
    repository = SqlAlchemyTranscriptionRepository(session)
    return TranscriptionService(repository=repository, queue_publisher=queue_publisher)


def get_upload_service(
    session: AsyncSession = Depends(get_db_session),
    storage: S3Storage = Depends(get_s3_storage),
) -> UploadService:
    repository = SqlAlchemyTranscriptionRepository(session)
    return UploadService(
        repository=repository,
        storage=storage,
    )
