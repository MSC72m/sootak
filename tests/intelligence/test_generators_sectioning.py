from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest

from sootak.modules.intelligence.application.generators import (
    ChaptersGenerator,
    SummaryGenerator,
    TasksGenerator,
    TranslationGenerator,
)
from sootak.modules.intelligence.domain.enums import SummaryMode
from sootak.platform.ai_client import AIClient, AssistantTurn
from sootak.platform.text import TranscriptSectioner
from sootak.platform.text.tokenization import HeuristicTokenCounter


if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Sequence

    from sootak.platform.ai_client import ChatMessage, StreamChunk, ToolSpec


_MARKERS = ("SECTION_A", "SECTION_B", "SECTION_C")


class _SectionAwareAiClient(AIClient):
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def run(
        self,
        *,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolSpec] = (),
        response_format: Any | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> AssistantTurn:
        system = messages[0].content or ""
        user = messages[1].content or ""
        self.calls.append((system, user))
        current_text = user.rsplit("Current section to process:\n", maxsplit=1)[-1]
        marker = next((value for value in _MARKERS if value in current_text), "NONE")
        if "summary editor" in system:
            reduced_markers = [value for value in _MARKERS if value in user]
            return AssistantTurn(
                content=json.dumps({"text": f"reduced {' '.join(reduced_markers)}"})
            )
        if getattr(response_format, "__name__", "") == "SummaryModelOutput":
            return AssistantTurn(content=json.dumps({"text": f"summary {marker}"}))
        if getattr(response_format, "__name__", "") == "TasksModelOutput":
            return AssistantTurn(content=json.dumps({"tasks": [{"title": f"task {marker}"}]}))
        if getattr(response_format, "__name__", "") == "TranslationModelOutput":
            return AssistantTurn(content=json.dumps({"text": f"translation {marker}"}))
        if getattr(response_format, "__name__", "") == "ChaptersModelOutput":
            return AssistantTurn(
                content=json.dumps(
                    {"chapters": [{"title": f"chapter {marker}", "content": marker}]}
                )
            )
        raise AssertionError(f"unexpected response model {response_format!r}")

    async def stream(
        self,
        *,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolSpec] = (),
        response_format: Any | None = None,
    ) -> AsyncIterator[StreamChunk]:
        raise NotImplementedError
        yield  # pragma: no cover


def _sectioner() -> TranscriptSectioner:
    return TranscriptSectioner(token_counter=HeuristicTokenCounter(1.0), max_tokens=45)


def _transcript() -> str:
    return "SECTION_A has important context. SECTION_B has important context. SECTION_C has important context."


def _map_markers(client: _SectionAwareAiClient) -> set[str]:
    return {
        marker
        for system, user in client.calls
        if "summary editor" not in system
        for marker in _MARKERS
        if marker in user
    }


@pytest.mark.asyncio
async def test_summary_reduces_all_token_bounded_sections() -> None:
    client = _SectionAwareAiClient()
    result = await SummaryGenerator(ai_client=client, sectioner=_sectioner()).generate(
        transcript=_transcript(), mode=SummaryMode.SHORT
    )

    assert _map_markers(client) == set(_MARKERS)
    assert all(marker in result.text for marker in _MARKERS)
    assert any("summary editor" in system for system, _user in client.calls)


@pytest.mark.asyncio
async def test_tasks_merge_all_sections_and_deduplicate_stably() -> None:
    client = _SectionAwareAiClient()
    result = await TasksGenerator(ai_client=client, sectioner=_sectioner()).generate(
        transcript=_transcript()
    )

    assert _map_markers(client) == set(_MARKERS)
    assert [task.title for task in result.tasks] == [f"task {marker}" for marker in _MARKERS]


@pytest.mark.asyncio
async def test_translation_concatenates_all_section_outputs() -> None:
    client = _SectionAwareAiClient()
    result = await TranslationGenerator(ai_client=client, sectioner=_sectioner()).generate(
        transcript=_transcript(), target_language="fa"
    )

    assert _map_markers(client) == set(_MARKERS)
    assert all(f"translation {marker}" in result.text for marker in _MARKERS)


@pytest.mark.asyncio
async def test_chapters_preserve_all_section_outputs_without_timestamp_fabrication() -> None:
    client = _SectionAwareAiClient()
    result = await ChaptersGenerator(ai_client=client, sectioner=_sectioner()).generate(
        transcript=_transcript()
    )

    assert _map_markers(client) == set(_MARKERS)
    assert [chapter.content for chapter in result.chapters] == list(_MARKERS)
    assert all(chapter.timestamp_sec is None for chapter in result.chapters)
