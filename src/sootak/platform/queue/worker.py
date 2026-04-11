from typing import Any

from sootak.common.ids import new_id
from sootak.modules.audio_chunking.config import ChunkConfig
from sootak.modules.audio_chunking.service import AudioChunkingService
from sootak.platform.asr.openai_api import OpenAiAsrAdapter
from sootak.platform.db.session import SessionFactory
from sootak.platform.queue.contracts import ChunkPayload, MessageEnvelope, PreparePayload
from sootak.platform.queue.broker import broker
from sootak.platform.queue.publisher import QueuePublisher
from sootak.platform.storage.s3 import S3Storage


@broker.task(task_name="transcription.prepare.v1")
async def transcription_prepare_task(message: dict[str, Any]) -> None:
    envelope = MessageEnvelope.model_validate(message)
    payload = PreparePayload.model_validate(envelope.payload)

    from sootak.modules.transcription.infrastructure.repositories import (
        SqlAlchemyTranscriptionRepository,
    )

    async with SessionFactory() as session:
        repository = SqlAlchemyTranscriptionRepository(session)
        claimed = await repository.claim_internal_message(idempotency_key=envelope.idempotency_key)
        if not claimed:
            result_ref = await repository.find_internal_message_result(
                idempotency_key=envelope.idempotency_key
            )
            if result_ref:
                return
            raise RuntimeError("prepare message is already being processed")

    try:
        async with SessionFactory() as session:
            repository = SqlAlchemyTranscriptionRepository(session)
            storage = S3Storage()
            chunking = AudioChunkingService()
            publisher = QueuePublisher()

            raw_path = await storage.download_to_tempfile(key=payload.audio_object_key)
            chunk_config = ChunkConfig(
                min_sec=payload.chunk_config["min_sec"],
                target_sec=payload.chunk_config["target_sec"],
                max_sec=payload.chunk_config["max_sec"],
                search_radius_sec=payload.chunk_config["search_radius_sec"],
                analysis_sample_rate=16000,
                analysis_channels=1,
                silence_noise_db=payload.chunk_config["silence_noise_db"],
                silence_min_duration_sec=payload.chunk_config["silence_min_duration_sec"],
                vad_enabled=True,
                frame_ms=30,
            )
            plan, chunk_paths, manifest_path, analysis_path = await chunking.plan_and_export(
                input_path=raw_path,
                config=chunk_config,
            )

            chunks: list[dict[str, object]] = []
            for idx, (record, chunk_path) in enumerate(zip(plan, chunk_paths, strict=True)):
                chunk_id = new_id("chk")
                chunk_key = f"chunks/{payload.transcription_id}/{idx:06d}.wav"
                await storage.upload_file(
                    key=chunk_key,
                    path=chunk_path,
                    metadata={
                        "job-id": payload.transcription_id,
                        "user-id": payload.user_id,
                        "artifact-type": "chunk",
                    },
                )
                chunks.append(
                    {
                        "chunk_id": chunk_id,
                        "chunk_index": idx,
                        "start_sec": record.start_sec,
                        "end_sec": record.end_sec,
                        "chunk_object_key": chunk_key,
                    }
                )

            manifest_key = f"manifests/{payload.transcription_id}/manifest.json"
            analysis_key = f"analysis/{payload.transcription_id}/analysis.log"
            await storage.upload_file(
                key=manifest_key,
                path=manifest_path,
                metadata={
                    "job-id": payload.transcription_id,
                    "user-id": payload.user_id,
                    "artifact-type": "manifest",
                },
            )
            await storage.upload_file(
                key=analysis_key,
                path=analysis_path,
                metadata={
                    "job-id": payload.transcription_id,
                    "user-id": payload.user_id,
                    "artifact-type": "analysis",
                },
            )

            await repository.create_chunks(transcription_id=payload.transcription_id, chunks=chunks)

            await repository.mark_processing(
                transcription_id=payload.transcription_id,
                trace_id=envelope.trace_id,
                event_type="job.processing.started.v1",
                payload={
                    "message_id": envelope.message_id,
                    "message_type": envelope.type,
                    "idempotency_key": envelope.idempotency_key,
                    "source_channel": payload.source_channel,
                    "manifest_object_key": manifest_key,
                    "analysis_object_key": analysis_key,
                    "chunk_total": len(chunks),
                },
            )

        for chunk in chunks:
            await publisher.publish_chunk(
                transcription_id=payload.transcription_id,
                chunk_id=str(chunk["chunk_id"]),
                chunk_index=int(chunk["chunk_index"]),
                chunk_object_key=str(chunk["chunk_object_key"]),
                start_sec=float(chunk["start_sec"]),
                end_sec=float(chunk["end_sec"]),
                language_hint=payload.language_hint,
                trace_id=envelope.trace_id,
            )

        async with SessionFactory() as session:
            repository = SqlAlchemyTranscriptionRepository(session)
            await repository.complete_internal_message(
                idempotency_key=envelope.idempotency_key,
                result_ref=payload.transcription_id,
            )
    except Exception:
        async with SessionFactory() as session:
            repository = SqlAlchemyTranscriptionRepository(session)
            await repository.release_internal_message(idempotency_key=envelope.idempotency_key)
        raise


@broker.task(task_name="transcription.chunk.v1")
async def transcription_chunk_task(message: dict[str, Any]) -> None:
    envelope = MessageEnvelope.model_validate(message)
    payload = ChunkPayload.model_validate(envelope.payload)

    from sootak.modules.transcription.infrastructure.repositories import (
        SqlAlchemyTranscriptionRepository,
    )

    async with SessionFactory() as session:
        repository = SqlAlchemyTranscriptionRepository(session)
        claimed = await repository.claim_internal_message(idempotency_key=envelope.idempotency_key)
        if not claimed:
            result_ref = await repository.find_internal_message_result(
                idempotency_key=envelope.idempotency_key
            )
            if result_ref:
                return
            raise RuntimeError("chunk message is already being processed")

    try:
        asr = OpenAiAsrAdapter()
        storage = S3Storage()
        chunk_local_path = await storage.download_to_tempfile(key=payload.chunk_object_key)
        transcript_raw = await asr.transcribe_file(
            file_path=chunk_local_path,
            language_hint=payload.language_hint,
        )

        async with SessionFactory() as session:
            repository = SqlAlchemyTranscriptionRepository(session)
            await repository.mark_chunk_done(
                transcription_id=payload.transcription_id,
                chunk_id=payload.chunk_id,
                transcript_raw=transcript_raw,
            )
            await repository.append_event(
                transcription_id=payload.transcription_id,
                trace_id=envelope.trace_id,
                event_type="chunk.transcription.received.v1",
                payload={
                    "chunk_id": payload.chunk_id,
                    "chunk_index": payload.chunk_index,
                    "chunk_object_key": payload.chunk_object_key,
                    "range": [payload.start_sec, payload.end_sec],
                    "transcript_raw": transcript_raw,
                },
            )
            await repository.complete_internal_message(
                idempotency_key=envelope.idempotency_key,
                result_ref=payload.chunk_id,
            )
    except Exception:
        async with SessionFactory() as session:
            repository = SqlAlchemyTranscriptionRepository(session)
            await repository.release_internal_message(idempotency_key=envelope.idempotency_key)
        raise
