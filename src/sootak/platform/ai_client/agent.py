from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, TypeVar

from pydantic import BaseModel

from sootak.platform.ai_client.errors import ToolLoopError, ToolLoopExceededError, UnknownToolError
from sootak.platform.ai_client.types import ChatMessage, StreamChunk


if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Sequence

    from sootak.platform.ai_client.base import AIClient
    from sootak.platform.ai_client.types import ToolCall, ToolSpec

OutputModelT = TypeVar("OutputModelT", bound=BaseModel)


class ToolLoopAgent:
    def __init__(
        self,
        *,
        client: AIClient,
        tools: Sequence[ToolSpec] = (),
        system_prompt: str | None = None,
        max_turns: int = 8,
    ) -> None:
        self._client = client
        self._tool_map = {t.name: t for t in tools}
        self._system_prompt = system_prompt
        self._max_turns = max_turns

    async def run(
        self,
        *,
        prompt: str,
        output_model: type[OutputModelT],
        system_prompt: str | None = None,
    ) -> OutputModelT:
        messages = self._init(prompt, system_prompt)

        for _ in range(self._max_turns):
            turn = await self._client.run(
                messages=messages,
                tools=tuple(self._tool_map.values()),
                response_format=output_model,
            )
            messages.append(
                ChatMessage(role="assistant", content=turn.content, tool_calls=turn.tool_calls)
            )

            if not turn.tool_calls:
                return _parse(output_model, turn.content)

            await self._exec_tools(messages, turn.tool_calls)

        raise ToolLoopExceededError(f"exceeded max_turns={self._max_turns}")

    async def stream(
        self,
        *,
        prompt: str,
        output_model: type[OutputModelT],
        system_prompt: str | None = None,
    ) -> AsyncIterator[StreamChunk]:
        messages = self._init(prompt, system_prompt)

        for _ in range(self._max_turns):
            text_parts: list[str] = []
            tool_calls: tuple[ToolCall, ...] = ()
            async for chunk in self._client.stream(
                messages=messages,
                tools=tuple(self._tool_map.values()),
                response_format=output_model,
            ):
                yield chunk
                if chunk.text:
                    text_parts.append(chunk.text)
                if chunk.tool_calls:
                    tool_calls = chunk.tool_calls

            messages.append(
                ChatMessage(
                    role="assistant",
                    content="".join(text_parts) or None,
                    tool_calls=tool_calls,
                )
            )
            if not tool_calls:
                yield StreamChunk(finished=True)
                return

            await self._exec_tools(messages, tool_calls)

        raise ToolLoopExceededError(f"exceeded max_turns={self._max_turns}")

    def _init(self, prompt: str, system_prompt: str | None) -> list[ChatMessage]:
        msgs: list[ChatMessage] = []
        sys = system_prompt if system_prompt is not None else self._system_prompt
        if sys is not None:
            msgs.append(ChatMessage(role="system", content=sys))
        msgs.append(ChatMessage(role="user", content=prompt))
        return msgs

    async def _exec_tools(
        self, messages: list[ChatMessage], tool_calls: tuple[ToolCall, ...]
    ) -> None:
        for tc in tool_calls:
            tool = self._tool_map.get(tc.name)
            if tool is None:
                raise UnknownToolError(f"unknown tool: {tc.name}")
            result = await tool.handler(tool.input_model.model_validate(tc.arguments))
            messages.append(
                ChatMessage(
                    role="tool",
                    content=_serialize(result),
                    tool_call_id=tc.id,
                )
            )



def _parse(model: type[OutputModelT], content: str | None) -> OutputModelT:
    if content is None:
        raise ToolLoopError("model returned no content")
    return model.model_validate_json(content.strip())


def _serialize(result: Any) -> str:
    if isinstance(result, BaseModel):
        return result.model_dump_json()
    if isinstance(result, str):
        return result
    return json.dumps(result, ensure_ascii=False, default=str)
