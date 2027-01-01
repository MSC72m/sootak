from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel
import pytest

from sootak.platform.ai_client import (
    AIClient,
    AssistantTurn,
    StreamChunk,
    ToolCall,
    ToolLoopAgent,
    ToolSpec,
    UnknownToolError,
)


if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Sequence

    from sootak.platform.ai_client import ChatMessage


class AddToolInput(BaseModel):
    left: int
    right: int


class FinalAnswer(BaseModel):
    answer: int


@dataclass
class _CallRecord:
    messages: list[ChatMessage]
    tools: list[ToolSpec]


@dataclass
class _FakeClient(AIClient):
    responses: list[AssistantTurn]
    calls: list[_CallRecord] = field(default_factory=list)

    async def run(
        self,
        *,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolSpec] = (),
        response_format: Any | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> AssistantTurn:
        self.calls.append(_CallRecord(messages=list(messages), tools=list(tools)))
        return self.responses.pop(0)

    async def stream(
        self,
        *,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolSpec] = (),
        response_format: Any | None = None,
    ) -> AsyncIterator[StreamChunk]:
        turn = await self.run(messages=messages, tools=tools, response_format=response_format)
        yield StreamChunk(text=turn.content, tool_calls=turn.tool_calls, finished=True)


@pytest.mark.asyncio
async def test_tool_loop_agent_runs_tool_then_returns_structured_output() -> None:
    async def add_tool(payload: AddToolInput) -> int:
        return payload.left + payload.right

    client = _FakeClient(
        responses=[
            AssistantTurn(
                content=None,
                tool_calls=(
                    ToolCall(
                        id="call_1",
                        name="add",
                        arguments={"left": 2, "right": 3},
                    ),
                ),
            ),
            AssistantTurn(content='{"answer": 5}'),
        ],
    )
    agent = ToolLoopAgent(
        client=client,
        tools=(
            ToolSpec(
                name="add",
                description="Add two integers",
                input_model=AddToolInput,
                handler=add_tool,
            ),
        ),
        system_prompt="You are a strict JSON assistant.",
        max_turns=4,
    )

    result = await agent.run(prompt="What is 2 + 3?", output_model=FinalAnswer)

    assert result == FinalAnswer(answer=5)
    assert len(client.calls) == 2
    first_call = client.calls[0]
    second_call = client.calls[1]
    assert [message.role for message in first_call.messages] == ["system", "user"]
    assert [message.role for message in second_call.messages] == [
        "system",
        "user",
        "assistant",
        "tool",
    ]
    assert second_call.messages[-1].tool_call_id == "call_1"


@pytest.mark.asyncio
async def test_tool_loop_agent_raises_for_unknown_tool() -> None:
    client = _FakeClient(
        responses=[
            AssistantTurn(
                tool_calls=(
                    ToolCall(
                        id="call_1",
                        name="missing_tool",
                        arguments={},
                    ),
                ),
            ),
        ],
    )
    agent = ToolLoopAgent(client=client)

    with pytest.raises(UnknownToolError):
        await agent.run(prompt="Use a tool", output_model=FinalAnswer)


@pytest.mark.asyncio
async def test_tool_loop_agent_stream_executes_tools() -> None:
    """stream() must append the assistant turn so tool calls actually fire.

    Regression: stream() never appended to ``messages``, so the tool loop
    always finished after the first stream without executing any tool.
    """

    async def add_tool(payload: AddToolInput) -> int:
        return payload.left + payload.right

    client = _FakeClient(
        responses=[
            AssistantTurn(
                content=None,
                tool_calls=(
                    ToolCall(id="call_1", name="add", arguments={"left": 2, "right": 3}),
                ),
            ),
            AssistantTurn(content='{"answer": 5}'),
        ],
    )
    agent = ToolLoopAgent(
        client=client,
        tools=(
            ToolSpec(
                name="add",
                description="Add two integers",
                input_model=AddToolInput,
                handler=add_tool,
            ),
        ),
        max_turns=4,
    )

    chunks = [chunk async for chunk in agent.stream(prompt="What is 2 + 3?", output_model=FinalAnswer)]

    assert len(client.calls) == 2
    second_call = client.calls[1]
    assert [message.role for message in second_call.messages] == [
        "user",
        "assistant",
        "tool",
    ]
    assert second_call.messages[-1].tool_call_id == "call_1"
    assert second_call.messages[1].tool_calls[0].name == "add"
    assert chunks[-1].finished is True
    assert any(chunk.text == '{"answer": 5}' for chunk in chunks)
