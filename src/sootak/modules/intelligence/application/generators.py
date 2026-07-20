import re

from pydantic import BaseModel, ValidationError

from sootak.modules.intelligence.application.schemas import (
    ChaptersModelOutput,
    SummaryModelOutput,
    TaskItem,
    TasksModelOutput,
    TranslationModelOutput,
)
from sootak.modules.intelligence.domain.enums import SummaryMode
from sootak.platform.ai_client import AIClient, ChatMessage, PromptManager


class FeatureGenerator:
    """Generic AI feature generator that avoids code duplication across features.

    Each feature provides its own prompt key, response model, and user-prompt
    template variables.  The generation loop (system prompt → user prompt →
    LLM call → structured parse) is shared.
    """

    def __init__(self, *, ai_client: AIClient, prompts: PromptManager | None = None) -> None:
        self._ai_client = ai_client
        self._prompts = prompts or PromptManager()

    @staticmethod
    def _repair_json(content: str) -> str | None:
        fence_pattern = re.compile(r'^```(?:json)?\s*\n?(.*?)\n?```\s*$', re.DOTALL)
        match = fence_pattern.search(content)
        if match:
            return match.group(1).strip()
        obj_match = re.search(r'\{.*\}', content, re.DOTALL)
        if obj_match:
            return obj_match.group(0)
        return None

    async def generate(
        self,
        *,
        prompt_key: str,
        response_model: type[BaseModel],
        transcript: str,
        **template_vars: object,
    ) -> BaseModel:
        system = self._prompts.get_system(prompt_key)
        user = self._prompts.get_user(prompt_key, transcript=transcript, **template_vars)
        turn = await self._ai_client.run(
            messages=(
                ChatMessage(role="system", content=system),
                ChatMessage(role="user", content=user),
            ),
            response_format=response_model,
        )
        if turn.content is None:
            raise ValueError(f"model returned no content for prompt_key={prompt_key}")
        content = turn.content.strip()
        try:
            return response_model.model_validate_json(content)
        except ValidationError:
            repaired = self._repair_json(content)
            if repaired is not None and repaired != content:
                return response_model.model_validate_json(repaired)
            raise


class SummaryGenerator:
    def __init__(self, *, ai_client: AIClient, prompts: PromptManager | None = None) -> None:
        self._gen = FeatureGenerator(ai_client=ai_client, prompts=prompts)

    async def generate(self, *, transcript: str, mode: SummaryMode) -> SummaryModelOutput:
        result = await self._gen.generate(
            prompt_key="summarize",
            response_model=SummaryModelOutput,
            transcript=transcript,
            style=mode.value,
        )
        if not isinstance(result, SummaryModelOutput):
            raise ValueError(f"unexpected model output type: {type(result).__name__}")
        return result


class TasksGenerator:
    def __init__(self, *, ai_client: AIClient, prompts: PromptManager | None = None) -> None:
        self._gen = FeatureGenerator(ai_client=ai_client, prompts=prompts)

    async def generate(self, *, transcript: str) -> TasksModelOutput:
        result = await self._gen.generate(
            prompt_key="tasks",
            response_model=TasksModelOutput,
            transcript=transcript,
        )
        if not isinstance(result, TasksModelOutput):
            raise ValueError(f"unexpected model output type: {type(result).__name__}")
        return result

    @staticmethod
    def tasks_from_output(output: TasksModelOutput) -> tuple[list[str], list[dict[str, object]]]:
        flat = [t.title for t in output.tasks]
        structured = [t.model_dump() for t in output.tasks]
        return flat, structured


class TranslationGenerator:
    def __init__(self, *, ai_client: AIClient, prompts: PromptManager | None = None) -> None:
        self._gen = FeatureGenerator(ai_client=ai_client, prompts=prompts)

    async def generate(self, *, transcript: str, target_language: str) -> TranslationModelOutput:
        result = await self._gen.generate(
            prompt_key="translate",
            response_model=TranslationModelOutput,
            transcript=transcript,
            target_language=target_language,
        )
        if not isinstance(result, TranslationModelOutput):
            raise ValueError(f"unexpected model output type: {type(result).__name__}")
        return result


class ChaptersGenerator:
    def __init__(self, *, ai_client: AIClient, prompts: PromptManager | None = None) -> None:
        self._gen = FeatureGenerator(ai_client=ai_client, prompts=prompts)

    async def generate(self, *, transcript: str) -> ChaptersModelOutput:
        result = await self._gen.generate(
            prompt_key="chapters",
            response_model=ChaptersModelOutput,
            transcript=transcript,
        )
        if not isinstance(result, ChaptersModelOutput):
            raise ValueError(f"unexpected model output type: {type(result).__name__}")
        return result

    @staticmethod
    def chapters_from_output(output: ChaptersModelOutput) -> list[dict[str, object]]:
        return [chapter.model_dump() for chapter in output.chapters]
