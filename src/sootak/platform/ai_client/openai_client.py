from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, cast

from openai import APIConnectionError, APIStatusError, APITimeoutError, AsyncOpenAI
from pydantic import BaseModel as PydanticBaseModel

from sootak.platform.ai_client.base import AIClient
from sootak.platform.ai_client.errors import (
    AiAPIError,
    AiConnectionError,
    AiRateLimitError,
    AiTimeoutError,
)
from sootak.platform.ai_client.types import AssistantTurn, StreamChunk, ToolCall


if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Sequence

    from sootak.platform.ai_client.types import ChatMessage, ToolSpec


class OpenAIChatClient(AIClient):
    def __init__(self, *, model: str, client: AsyncOpenAI | None = None) -> None:
        self._model = model
        self._client = client or AsyncOpenAI()

    async def run(
        self,
        *,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolSpec] = (),
        response_format: Any | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> AssistantTurn:
        resp = await self._call(messages, tools, response_format, temperature, max_tokens)
        msg = resp.choices[0].message
        return AssistantTurn(
            content=msg.content,
            tool_calls=tuple(
                ToolCall(id=c.id, name=c.function.name, arguments=json.loads(c.function.arguments or "{}"))
                for c in (msg.tool_calls or ())
            ),
        )

    async def stream(
        self,
        *,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolSpec] = (),
        response_format: Any | None = None,
    ) -> AsyncIterator[StreamChunk]:
        payload = self._payload(messages, tools, response_format)
        payload["stream"] = True
        payload["stream_options"] = {"include_usage": True}

        resp = await self._call_raw(payload)
        tc_acc: dict[int, dict[str, str]] = {}

        async for chunk in resp:
            delta = chunk.choices[0].delta if chunk.choices else None
            if delta is None:
                continue

            text = delta.content or None

            if hasattr(delta, "tool_calls") and delta.tool_calls:
                for tc in delta.tool_calls:
                    a = tc_acc.setdefault(tc.index, {"id": "", "name": "", "args": ""})
                    if tc.id:
                        a["id"] = tc.id
                    if tc.function and tc.function.name:
                        a["name"] = tc.function.name
                    if tc.function and tc.function.arguments:
                        a["args"] += tc.function.arguments

            if text:
                yield StreamChunk(text=text)

        final = tuple(
            ToolCall(id=a["id"], name=a["name"], arguments=json.loads(a["args"] or "{}"))
            for a in tc_acc.values()
            if a["id"]
        )
        yield StreamChunk(tool_calls=final, finished=True)

    def _payload(
        self,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolSpec],
        response_format: Any | None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        out: dict[str, Any] = {
            "model": self._model,
            "messages": [self._msg(m) for m in messages],
        }
        if tools:
            out["tools"] = [t.to_openai_tool() for t in tools]
            out["tool_choice"] = "auto"
        if response_format is not None:
            out["response_format"] = self._rfmt(response_format)
        if temperature is not None:
            out["temperature"] = temperature
        if max_tokens is not None:
            out["max_tokens"] = max_tokens
        return out

    async def _call(
        self,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolSpec],
        response_format: Any | None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> Any:
        return await self._call_raw(
            self._payload(messages, tools, response_format, temperature, max_tokens)
        )

    async def _call_raw(self, payload: dict[str, Any]) -> Any:
        try:
            return await self._client.chat.completions.create(**payload)
        except APITimeoutError as e:
            raise AiTimeoutError(str(e) or "timed out") from e
        except APIConnectionError as e:
            raise AiConnectionError(str(e) or "connection failed") from e
        except APIStatusError as e:
            _api_err(e)

    @staticmethod
    def _msg(m: ChatMessage) -> dict[str, Any]:
        out: dict[str, Any] = {"role": m.role, "content": m.content}
        if m.role == "assistant" and m.tool_calls:
            out["tool_calls"] = [
                {"id": tc.id, "type": "function", "function": {"name": tc.name, "arguments": json.dumps(tc.arguments)}}
                for tc in m.tool_calls
            ]
            if m.content is None:
                out["content"] = None
        if m.role == "tool":
            out["tool_call_id"] = m.tool_call_id
        return out

    @staticmethod
    def _rfmt(fmt: Any) -> dict[str, Any]:
        if isinstance(fmt, type) and issubclass(fmt, PydanticBaseModel):
            schema = fmt.model_json_schema()
            _strict(schema)
            return {"type": "json_schema", "json_schema": {"name": fmt.__name__, "strict": True, "schema": schema}}
        return cast(dict[str, Any], fmt)


def _strict_properties(s: dict[str, Any]) -> None:
    """Mark every property required; genuinely-optional ones become nullable."""
    properties = s.get("properties")
    if isinstance(properties, dict) and properties:
        originally_required = set(s.get("required") or [])
        s["required"] = list(properties.keys())
        for name, prop in properties.items():
            if not isinstance(prop, dict):
                continue
            if name not in originally_required and "$ref" not in prop:
                # Optional in the source model -> must accept null.
                s["properties"][name] = {
                    "anyOf": [prop if "anyOf" not in prop else {"type": prop.get("type", "string")}, {"type": "null"}],
                }


def _strict_property_children(s: dict[str, Any]) -> None:
    for p in (s.get("properties") or {}).values():
        if isinstance(p, dict):
            if p.get("type") == "object":
                p.setdefault("additionalProperties", False)
            _strict(p)
        elif isinstance(p, dict) or "anyOf" in p:
            for sub in p.get("anyOf", []):
                if isinstance(sub, dict):
                    if sub.get("type") == "object":
                        sub.setdefault("additionalProperties", False)
                    _strict(sub)


def _strict_children(s: dict[str, Any]) -> None:
    """Recurse into nested property/item/combinator subschemas."""
    _strict_property_children(s)
    if isinstance(s.get("items"), dict):
        _strict(s["items"])
    for k in ("anyOf", "oneOf", "allOf"):
        for sub in s.get(k, []):
            if isinstance(sub, dict):
                _strict(sub)

def _strict(s: dict[str, Any]) -> None:
    """Make a JSON schema compliant with OpenAI structured-outputs strict mode.

    Strict mode requires EVERY property to be listed in ``required``, and
    fields that are genuinely optional must be declared nullable
    (``anyOf: [T, null]``). Pydantic omits defaulted fields from ``required``
    (e.g. ``TaskItem(owner: str | None = None)``), so such schemas were
    rejected with HTTP 400 on every call.
    """
    s["additionalProperties"] = False
    _strict_properties(s)
    _strict_children(s)

def _api_err(exc: APIStatusError) -> None:
    sc = exc.status_code
    if sc == 429:
        ra = exc.response.headers.get("retry-after") if exc.response else None
        raise AiRateLimitError("rate limited", retry_after=float(ra) if ra else None) from exc
    if sc >= 500:
        raise AiAPIError(f"server error ({sc})", status_code=sc) from exc
    raise AiAPIError(f"api error ({sc}): {exc.message}", status_code=sc) from exc


def build_ai_client(*, model: str | None = None) -> OpenAIChatClient:
    from sootak.common.config import get_settings

    s = get_settings()
    return OpenAIChatClient(
        model=model or s.ai_model,
        # ``timeout`` was previously unwired (dead config): a hung AI call held
        # a queue worker for the SDK default of 10 minutes, x3 SDK retries.
        client=AsyncOpenAI(
            api_key=s.ai_api_key,
            base_url=s.ai_api_base_url,
            timeout=s.ai_timeout_sec,
            max_retries=s.ai_max_retries,
        ),
    )
