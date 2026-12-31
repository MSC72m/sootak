from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any


if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Sequence

    from sootak.platform.ai_client.types import AssistantTurn, ChatMessage, StreamChunk, ToolSpec


class AIClient(ABC):
    @abstractmethod
    async def run(
        self,
        *,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolSpec] = (),
        response_format: Any | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> AssistantTurn:
        raise NotImplementedError

    @abstractmethod
    async def stream(
        self,
        *,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolSpec] = (),
        response_format: Any | None = None,
    ) -> AsyncIterator[StreamChunk]:
        raise NotImplementedError
        yield
