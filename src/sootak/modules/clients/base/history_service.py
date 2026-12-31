"""Shared platform command/worker services for Telegram-clone adapters.

Extracted from the Bale implementation: one parameterized implementation
serves Bale and Telegram. Platform differences live in
:class:`PlatformCommandConfig` (MiniApp URL, confirmation flow, AI/purchase
in bot, download limits) and in thin per-platform subclasses.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from sootak.modules.clients.base.command_helpers import (
    _RUNNING_STAGES,
    _is_pending_transcription_id,
)
from sootak.modules.clients.base.contracts import (
    HistoryItemSummary,
)
from sootak.modules.clients.base.formatter import (
    PlatformNavFormatter,
    PlatformStatusFormatter,
)
from sootak.modules.clients.base.state_store import RedisAdapterStateStore


logger = logging.getLogger(__name__)










if TYPE_CHECKING:
    from sootak.modules.clients.base.command_helpers import CommandServiceHost

    _HostBase = CommandServiceHost
else:
    _HostBase = object  # type: ignore[valid-type, assignment]


class HistoryCommandMixin(_HostBase):
    """Extracted method cluster of PlatformCommandService (see command_service)."""

    async def history(self, *, chat_id: str) -> None:
        # Same interactive experience regardless of entry point (button vs
        # command) — previously the command sent a dead-end plain-text list.
        items = [
            HistoryItemSummary(
                transcription_id=item["transcription_id"],
                stage_label=item["stage_label"],
                progress=item["progress"],
                snippet=item["snippet"],
            )
            for item in await self._recent_task_summaries(chat_id=chat_id, limit=5)
        ]
        page = PlatformNavFormatter(
            ai_in_bot=self._config.ai_in_bot, in_bot_purchase=self._config.in_bot_purchase
        ).render_history_root(items=items)
        await self._nav_service.show_page(chat_id=chat_id, page=page)


    async def _resolve_active_transcription_id(self, *, chat_id: str) -> str | None:
        active_transcription_id = await self._adapter.state_store.get_active_transcription_id(
            platform=self._platform,
            chat_id=chat_id,
        )
        if active_transcription_id:
            return active_transcription_id

        recent_last = await self._adapter.state_store.get_recent_last_transcription_id(
            platform=self._platform,
            chat_id=chat_id,
        )
        if recent_last:
            return recent_last

        state_store = self._adapter.state_store
        if isinstance(state_store, RedisAdapterStateStore):
            recovered = await state_store.find_latest_transcription_id_for_chat(
                platform=self._platform,
                chat_id=chat_id,
            )
            if recovered:
                await state_store.set_active_transcription_id(
                    platform=self._platform,
                    chat_id=chat_id,
                    transcription_id=recovered,
                )
                return recovered

        return None


    async def _recent_transcription_ids(self, *, chat_id: str, limit: int = 5) -> list[str]:
        ids: list[str] = []
        active = await self._adapter.state_store.get_active_transcription_id(
            platform=self._platform, chat_id=chat_id
        )
        if active and not _is_pending_transcription_id(active):
            ids.append(active)

        recent = await self._adapter.state_store.get_recent_last_transcription_id(
            platform=self._platform,
            chat_id=chat_id,
        )
        if recent and recent not in ids:
            ids.append(recent)

        state_store = self._adapter.state_store
        if isinstance(state_store, RedisAdapterStateStore):
            discovered = await state_store.find_recent_transcription_ids_for_chat(
                platform=self._platform,
                chat_id=chat_id,
                limit=max(limit, 5),
            )
            for transcription_id in discovered:
                if transcription_id not in ids:
                    ids.append(transcription_id)
                if len(ids) >= limit:
                    break
        return ids[:limit]


    async def _recent_task_summaries(self, *, chat_id: str, limit: int) -> list[dict[str, str]]:
        summaries: list[dict[str, str]] = []
        for transcription_id in await self._recent_transcription_ids(
            chat_id=chat_id, limit=max(limit, 6)
        ):
            if _is_pending_transcription_id(transcription_id):
                continue
            try:
                view = await self._adapter.backend_api.get_transcription_status(
                    transcription_id=transcription_id,
                    chat_id=chat_id,
                )
            except Exception:
                continue
            summaries.append(
                {
                    "transcription_id": transcription_id,
                    "stage": view.stage.value,
                    "stage_label": PlatformStatusFormatter.stage_label(view.stage),
                    "progress": f"{view.progress_percentage}%",
                    "snippet": PlatformStatusFormatter.latest_transcript_snippet(
                        view.partial_preview, max_chars=72
                    ),
                }
            )
            if len(summaries) >= limit:
                break
        return summaries


    async def _running_task_summaries(
        self, *, chat_id: str, limit: int = 5
    ) -> list[dict[str, str]]:
        running_values = {stage.value for stage in _RUNNING_STAGES}
        summaries = await self._recent_task_summaries(chat_id=chat_id, limit=max(limit, 8))
        return [item for item in summaries if item["stage"] in running_values][:limit]
