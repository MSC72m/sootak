"""Cleanup worker service: runs LLM cleanup on completed transcription jobs."""

from __future__ import annotations

import json
import logging
import time
from typing import TYPE_CHECKING

from sootak.common.config import get_settings
from sootak.modules.transcription.application.cleanup_service import TranscriptCleanupService
from sootak.modules.transcription.application.postprocessing import (
    DictationRoute,
    expand_snippets,
    parse_snippets,
    resolve_dictation_route,
)
from sootak.modules.transcription.application.worker_services import _run_idempotent_worker_job
from sootak.platform.ai_client import build_ai_client
from sootak.platform.metrics.store import get_metrics_store
from sootak.platform.text import TranscriptSectioner, build_token_counter


if TYPE_CHECKING:
    from sootak.modules.transcription.application.contracts import WorkerTranscriptionRepository
    from sootak.platform.queue.contracts import CleanupPayload, MessageEnvelope


logger = logging.getLogger(__name__)
metrics_store = get_metrics_store()


class CleanupWorkerService:
    def __init__(
        self,
        *,
        repository: WorkerTranscriptionRepository,
    ) -> None:
        self._repository = repository
        self._settings = get_settings()

    async def handle(self, envelope: MessageEnvelope, payload: CleanupPayload) -> None:
        async def core_work() -> tuple[str, dict[str, object]]:
            entity = await self._repository.get_by_id(payload.transcription_id)
            if entity is None:
                return payload.transcription_id, {"status": "not_found"}
            if not entity.raw_complete_text:
                await self._repository.update_cleanup(
                    transcription_id=payload.transcription_id,
                    cleaned_text=None,
                    status="failed",
                    metadata=json.dumps({"error": "no raw text"}),
                )
                return payload.transcription_id, {"status": "skipped_no_raw"}

            route = resolve_dictation_route(
                cleanup_enabled=self._settings.asr_cleanup_enabled,
                agent_enabled=self._settings.asr_agent_enabled,
                agent_invoked=False,
            )
            # Agent execution is deliberately opt-in and not wired to a command
            # executor yet; ordinary transcription always uses cleanup/skip.
            if route == DictationRoute.SKIP:
                await self._repository.update_cleanup(
                    transcription_id=payload.transcription_id,
                    cleaned_text=entity.raw_complete_text,
                    status="skipped",
                    metadata=json.dumps({"route": route}),
                )
                return payload.transcription_id, {"status": "skipped"}

            started = time.monotonic()
            # Build the sectioner from global config (shared with intelligence features).
            sectioner = TranscriptSectioner(
                token_counter=build_token_counter(),
                max_tokens=self._settings.text_section_max_tokens,
                overlap_tokens=self._settings.text_section_overlap_tokens,
            )
            cleanup_service = TranscriptCleanupService(
                ai_client=build_ai_client(model=self._settings.asr_cleanup_model or None),
                sectioner=sectioner,
                temperature=self._settings.asr_cleanup_temperature,
                language_policy=self._settings.asr_cleanup_language_policy,
            )

            result = await cleanup_service.cleanup(
                transcript=entity.raw_complete_text,
                language_hint=payload.language_hint,
            )
            final_text = result.cleaned_text if result.applied else entity.raw_complete_text
            snippets = parse_snippets(self._settings.asr_snippets_json)
            if snippets:
                final_text = expand_snippets(final_text, snippets)

            duration_ms = max(0.0, (time.monotonic() - started) * 1000.0)
            # Persist the result (failure -> raw is already baked into CleanupResult).
            metadata = {
                "route": route,
                "section_count": result.section_count,
                "failure": result.failure,
                "cleanup_model": self._settings.asr_cleanup_model or self._settings.ai_model,
                "snippets_expanded": bool(snippets),
            }
            status = "ok" if result.applied else "failed"
            await self._repository.update_cleanup(
                transcription_id=payload.transcription_id,
                cleaned_text=final_text,
                status=status,
                metadata=json.dumps(metadata),
            )
            await metrics_store.record(
                metric_name="transcription_cleanup_duration_ms",
                value=duration_ms,
                tags={"status": status, "route": route},
            )
            return payload.transcription_id, {"status": status, "sections": float(result.section_count)}

        async def error_handler(exc: Exception) -> bool:
            logger.exception(
                "cleanup worker failed",
                extra={"transcription_id": payload.transcription_id},
            )
            await self._repository.update_cleanup(
                transcription_id=payload.transcription_id,
                cleaned_text=None,
                status="failed",
                metadata=json.dumps({"error": str(exc)[:500]}),
            )
            return False  # Don't retry cleanup failures; already fell back to raw.

        await _run_idempotent_worker_job(
            repository=self._repository,
            envelope=envelope,
            payload=payload,
            core_work=core_work,
            error_handler=error_handler,
            metric_name_prefix="worker_cleanup",
        )
