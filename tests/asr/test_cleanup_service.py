"""Task 9: TranscriptCleanupService + language-specific instructions."""

from collections.abc import AsyncIterator, Sequence
from typing import Any

from sootak.modules.transcription.application.cleanup_service import (
    TranscriptCleanupService,
    resolve_language_instruction,
)
from sootak.platform.ai_client import AIClient, AssistantTurn, ChatMessage, StreamChunk, ToolSpec
from sootak.platform.text import HeuristicTokenCounter, TranscriptSectioner


class _FakeAI(AIClient):
    def __init__(self, responder, *, fail: bool = False) -> None:
        self._responder = responder
        self._fail = fail
        self.system_prompts: list[str] = []
        self.temperatures: list[float | None] = []
        self.calls = 0

    async def run(
        self,
        *,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolSpec] = (),
        response_format: Any | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> AssistantTurn:
        self.calls += 1
        self.system_prompts.append(messages[0].content or "")
        self.temperatures.append(temperature)
        if self._fail:
            raise RuntimeError("model exploded")
        return AssistantTurn(content=self._responder(messages[1].content or ""))

    async def stream(
        self,
        *,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolSpec] = (),
        response_format: Any | None = None,
    ) -> AsyncIterator[StreamChunk]:
        raise NotImplementedError
        yield  # pragma: no cover


def _sectioner(max_tokens: int = 1000) -> TranscriptSectioner:
    return TranscriptSectioner(token_counter=HeuristicTokenCounter(4.0), max_tokens=max_tokens)


def test_resolve_language_instruction() -> None:
    assert "Persian" in resolve_language_instruction("fa", None)
    assert "English" in resolve_language_instruction("en", None)
    # auto derives from the hint
    assert "Persian" in resolve_language_instruction("auto", "fa")
    assert "English" in resolve_language_instruction("auto", "en-US")
    assert "original language" in resolve_language_instruction("auto", None)


async def test_cleanup_applies_and_merges_sections() -> None:
    def _clean_only(body: str) -> str:
        # Real models return just the cleaned text (not the prompt); emulate by
        # stripping the instruction preamble / leading-context scaffolding.
        if "Text to clean:\n" in body:
            return body.rsplit("Text to clean:\n", 1)[-1].upper()
        return body.split("\n\n", 1)[-1].upper()

    ai = _FakeAI(_clean_only)
    service = TranscriptCleanupService(
        ai_client=ai, sectioner=_sectioner(max_tokens=10), temperature=0.2, language_policy="en"
    )
    transcript = " ".join(f"sentence {i} here." for i in range(40))
    result = await service.cleanup(transcript=transcript, language_hint="en")

    assert result.applied is True
    assert result.section_count >= 2
    assert ai.calls == result.section_count
    assert result.cleaned_text == result.cleaned_text.upper()
    # low temperature honored
    assert all(t == 0.2 for t in ai.temperatures)


async def test_cleanup_uses_persian_instruction_for_fa() -> None:
    ai = _FakeAI(lambda body: body)
    service = TranscriptCleanupService(ai_client=ai, sectioner=_sectioner(), language_policy="auto")
    await service.cleanup(transcript="سلام دنیا. حال شما خوب است.", language_hint="fa")
    assert "Persian" in ai.system_prompts[0]


async def test_cleanup_failure_falls_back_to_raw() -> None:
    ai = _FakeAI(lambda body: body, fail=True)
    service = TranscriptCleanupService(ai_client=ai, sectioner=_sectioner())
    raw = "um so like this is the raw text."
    result = await service.cleanup(transcript=raw, language_hint="en")
    assert result.applied is False
    assert result.cleaned_text == raw
    assert result.failure is not None


async def test_cleanup_empty_transcript() -> None:
    ai = _FakeAI(lambda body: body)
    service = TranscriptCleanupService(ai_client=ai, sectioner=_sectioner())
    result = await service.cleanup(transcript="   ", language_hint=None)
    assert result.applied is False
    assert result.cleaned_text == ""
    assert ai.calls == 0
