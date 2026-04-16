from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from sootak.modules.transcription.application.services import TranscriptionService
from sootak.modules.transcription.infrastructure.repositories import (
    SqlAlchemyTranscriptionRepository,
)
from sootak.platform.db.session import get_db_session
from sootak.platform.queue.publisher import QueuePublisher
from sootak.platform.storage.s3 import S3Storage


def get_transcription_service(
    session: AsyncSession = Depends(get_db_session),
) -> TranscriptionService:
    repository = SqlAlchemyTranscriptionRepository(session)
    publisher = QueuePublisher()
    storage = S3Storage()
    return TranscriptionService(repository=repository, queue_publisher=publisher, storage=storage)
