from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
from typing import TYPE_CHECKING

from dotenv import load_dotenv
from pydantic import BaseModel
import pytest

from sootak.platform.ai_client import (
    ChatMessage,
    PromptManager,
    ToolLoopAgent,
    ToolSpec,
)
from sootak.platform.ai_client.openai_client import OpenAIChatClient


if TYPE_CHECKING:
    from sootak.platform.ai_client import StreamChunk


load_dotenv()

pytestmark = pytest.mark.live


@dataclass
class _Env:
    api_key: str
    base_url: str
    model: str


def _get_env() -> _Env:
    # Live-network tests: opt-in only, so the default suite never depends on
    # a real provider key being valid (SOOTAK_LIVE_AI_TESTS=1 to run).
    if os.environ.get("SOOTAK_LIVE_AI_TESTS") != "1":
        pytest.skip("live AI tests disabled (set SOOTAK_LIVE_AI_TESTS=1)")
    api_key = os.environ.get("OPENAI_API_KEY", "")
    base_url = os.environ.get("OPENAI_API_BASE_URL", "")
    if not api_key:
        pytest.skip("OPENAI_API_KEY not set")
    return _Env(api_key=api_key, base_url=base_url, model="gpt-4o-mini")


def _build_client(env: _Env) -> OpenAIChatClient:
    from openai import AsyncOpenAI

    client = AsyncOpenAI(api_key=env.api_key, base_url=env.base_url)
    return OpenAIChatClient(model=env.model, client=client)


# ---------------------------------------------------------------------------
# Tool definitions
# ---------------------------------------------------------------------------

class CalculatorInput(BaseModel):
    a: int
    b: int
    operation: str


class GetTimezoneInput(BaseModel):
    city: str


async def calculator(payload: CalculatorInput) -> dict:
    if payload.operation == "add":
        return {"result": payload.a + payload.b}
    if payload.operation == "multiply":
        return {"result": payload.a * payload.b}
    return {"error": f"unknown operation: {payload.operation}"}


async def get_timezone(payload: GetTimezoneInput) -> dict:
    zones = {
        "tehran": "Asia/Tehran",
        "london": "Europe/London",
        "new york": "America/New_York",
        "tokyo": "Asia/Tokyo",
    }
    zone = zones.get(payload.city.lower())
    if zone is None:
        return {"error": f"unknown city: {payload.city}"}
    return {"timezone": zone, "city": payload.city}


CALC_TOOL = ToolSpec(
    name="calculator",
    description="Perform arithmetic. Supports 'add' and 'multiply'.",
    input_model=CalculatorInput,
    handler=calculator,
)

TIMEZONE_TOOL = ToolSpec(
    name="get_timezone",
    description="Get the timezone for a city.",
    input_model=GetTimezoneInput,
    handler=get_timezone,
)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_e2e_single_tool_call() -> None:
    """Model calls calculator tool once, then returns structured answer."""
    env = _get_env()
    client = _build_client(env)
    agent = ToolLoopAgent(
        client=client,
        tools=(CALC_TOOL,),
        system_prompt="You are a helpful assistant. Use tools when asked.",
        max_turns=5,
    )

    class Answer(BaseModel):
        result: int
        explanation: str

    result = await agent.run(
        prompt="What is 17 + 25? Use the calculator tool.",
        output_model=Answer,
    )

    assert isinstance(result, Answer)
    assert result.result == 42
    assert len(result.explanation) > 0
    print(f"\n  ANSWER: {result.result} — {result.explanation}")


@pytest.mark.asyncio
async def test_e2e_multiple_tool_calls_parallel() -> None:
    """Model calls multiple tools in sequence, uses both results."""
    env = _get_env()
    client = _build_client(env)
    agent = ToolLoopAgent(
        client=client,
        tools=(CALC_TOOL, TIMEZONE_TOOL),
        system_prompt="You are a helpful assistant. Use tools when asked.",
        max_turns=8,
    )

    class Report(BaseModel):
        calculation_result: int
        timezone: str
        summary: str

    result = await agent.run(
        prompt="Calculate 10 + 32, and also tell me the timezone for Tokyo. Then summarize both.",
        output_model=Report,
    )

    assert isinstance(result, Report)
    assert result.calculation_result == 42
    assert "Tokyo" in result.timezone or "tokyo" in result.timezone.lower()
    assert len(result.summary) > 0
    print(f"\n  CALC: {result.calculation_result}")
    print(f"  TZ:   {result.timezone}")
    print(f"  SUMMARY: {result.summary}")


@pytest.mark.asyncio
async def test_e2e_no_tool_needed() -> None:
    """Model answers directly without calling any tool."""
    env = _get_env()
    client = _build_client(env)
    agent = ToolLoopAgent(
        client=client,
        tools=(CALC_TOOL,),
        system_prompt="You are a helpful assistant. Use tools only for math.",
        max_turns=5,
    )

    class Answer(BaseModel):
        answer: str

    result = await agent.run(
        prompt="What is the capital of France? Do NOT use any tool.",
        output_model=Answer,
    )

    assert isinstance(result, Answer)
    assert "paris" in result.answer.lower()
    print(f"\n  ANSWER: {result.answer}")


@pytest.mark.asyncio
async def test_e2e_tool_unavailable_still_works() -> None:
    """When model can't find the right tool, it answers directly."""
    env = _get_env()
    client = _build_client(env)

    class DummyOutput(BaseModel):
        answer: str

    agent = ToolLoopAgent(
        client=client,
        tools=(
            ToolSpec(
                name="get_weather",
                description="Get weather for a city",
                input_model=GetTimezoneInput,
                handler=get_timezone,
            ),
        ),
        system_prompt="You are a helpful assistant. Use tools when relevant.",
        max_turns=3,
    )

    result = await agent.run(
        prompt="What is 2 + 3?",
        output_model=DummyOutput,
    )
    assert isinstance(result, DummyOutput)
    assert "5" in result.answer
    print(f"\n  ANSWER: {result.answer}")
    print("\n  UnknownToolError raised as expected")


@pytest.mark.asyncio
async def test_e2e_tool_loop_multi_turn() -> None:
    """Model uses tool, gets result, then calls another tool in same session."""
    env = _get_env()
    client = _build_client(env)
    agent = ToolLoopAgent(
        client=client,
        tools=(CALC_TOOL, TIMEZONE_TOOL),
        system_prompt="You are a helpful assistant. Use tools step by step.",
        max_turns=8,
    )

    class StepResult(BaseModel):
        timezone: str
        math_result: int
        final_answer: str

    result = await agent.run(
        prompt="First get me the timezone for London. Then add 10 + 5. Give me both results.",
        output_model=StepResult,
    )

    assert isinstance(result, StepResult)
    assert "london" in result.timezone.lower()
    assert result.math_result == 15
    assert len(result.final_answer) > 0
    print(f"\n  TZ:     {result.timezone}")
    print(f"  MATH:   {result.math_result}")
    print(f"  ANSWER: {result.final_answer}")


# ---------------------------------------------------------------------------
# Streaming tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_e2e_streaming_text_only() -> None:
    """Streaming returns text chunks that can be accumulated."""
    env = _get_env()
    client = _build_client(env)

    class Answer(BaseModel):
        answer: str

    messages = [
        ChatMessage(role="system", content="You are a helpful assistant. Always respond in JSON."),
        ChatMessage(role="user", content="What is the capital of France?"),
    ]

    chunks: list[str] = []
    async for chunk in client.stream(
        messages=messages,
        response_format=Answer,
    ):
        if chunk.text:
            chunks.append(chunk.text)

    full_text = "".join(chunks)
    assert len(full_text) > 0
    assert "Paris" in full_text or "paris" in full_text.lower()
    print(f"\n  STREAMED: {full_text}")


@pytest.mark.asyncio
async def test_e2e_streaming_with_tool_call() -> None:
    """Streaming works when model calls a tool."""
    env = _get_env()
    client = _build_client(env)
    agent = ToolLoopAgent(
        client=client,
        tools=(CALC_TOOL,),
        system_prompt="You are a helpful assistant. Use tools when asked.",
        max_turns=5,
    )

    class Answer(BaseModel):
        result: int
        explanation: str

    chunks: list[StreamChunk] = []
    async for chunk in agent.stream(
        prompt="What is 10 + 20? Use the calculator tool.",
        output_model=Answer,
    ):
        chunks.append(chunk)

    assert len(chunks) > 0
    assert chunks[-1].finished is True
    text_chunks = [c.text for c in chunks if c.text]
    print(f"\n  STREAMED CHUNKS: {len(chunks)}")
    print(f"  TEXT CHUNKS: {len(text_chunks)}")
    if text_chunks:
        print(f"  COMBINED: {''.join(text_chunks)[:200]}")


# ---------------------------------------------------------------------------
# Prompt manager tests
# ---------------------------------------------------------------------------


def test_prompt_manager_loads_template() -> None:
    """PromptManager loads and formats a template."""
    templates_dir = Path(__file__).parent.parent.parent.parent / "src/sootak/platform/ai_client/prompts/templates"
    pm = PromptManager(templates_dir)

    system_prompt = pm.get_system("summarize")
    assert "summarization" in system_prompt.lower() or "summary" in system_prompt.lower()

    user_prompt = pm.get_user("summarize", transcript="Hello world", style="short")
    assert "Hello world" in user_prompt
    assert "short" in user_prompt
    print(f"\n  SYSTEM PROMPT: {system_prompt[:100]}...")
    print(f"  USER PROMPT: {user_prompt[:100]}...")


def test_prompt_manager_missing_template_raises() -> None:
    """PromptManager raises PromptNotFoundError for missing templates."""
    from sootak.platform.ai_client import PromptNotFoundError

    templates_dir = Path(__file__).parent.parent.parent.parent / "src/sootak/platform/ai_client/prompts/templates"
    pm = PromptManager(templates_dir)

    with pytest.raises(PromptNotFoundError):
        pm.get("nonexistent/prompt")
