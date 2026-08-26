from __future__ import annotations

from collections.abc import Awaitable, Callable
import re
from typing import TYPE_CHECKING

from pydantic import BaseModel, ValidationError

from sootak.modules.intelligence.application.schemas import (
    ChaptersModelOutput,
    SummaryModelOutput,
    TasksModelOutput,
    TranslationModelOutput,
)
from sootak.modules.intelligence.domain.enums import SummaryMode
from sootak.platform.ai_client import ChatMessage, PromptManager


if TYPE_CHECKING:
    from sootak.modules.intelligence.application.schemas import ChapterItem, TaskItem
    from sootak.platform.ai_client import AIClient
    from sootak.platform.text import TranscriptSectioner


ResultMerger = Callable[
    [type[BaseModel], list[BaseModel], dict[str, object]], Awaitable[BaseModel]
]


class FeatureGenerator:
    """Generate context-safe AI features over a whole transcript.

    Long transcripts are mapped across disjoint, token-bounded sections. A
    caller must provide a result merger for multi-section outputs; failing
    explicitly is safer than silently omitting sections.
    """

    def __init__(
        self,
        *,
        ai_client: AIClient,
        prompts: PromptManager | None = None,
        sectioner: TranscriptSectioner | None = None,
        result_merger: ResultMerger | None = None,
        temperature: float = 0.2,
    ) -> None:
        self._ai_client = ai_client
        self._prompts = prompts or PromptManager()
        self._sectioner = sectioner
        self._result_merger = result_merger
        # Deterministic outputs: provider-default temperature (~1.0) invited
        # hallucinated tasks and run-to-run unstable summaries.
        self._temperature = temperature

    @staticmethod
    def _repair_json(content: str) -> str | None:
        fence_pattern = re.compile(r"^```(?:json)?\s*\n?(.*?)\n?```\s*$", re.DOTALL)
        match = fence_pattern.search(content)
        if match:
            return match.group(1).strip()
        obj_match = re.search(r"\{.*\}", content, re.DOTALL)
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
        sections = self._sectioner.split(transcript) if self._sectioner is not None else []
        if len(sections) <= 1:
            return await self._generate_single(
                prompt_key=prompt_key,
                response_model=response_model,
                transcript=transcript,
                template_vars=dict(template_vars),
            )

        section_results: list[BaseModel] = []
        for section in sections:
            section_results.append(
                await self._generate_single(
                    prompt_key=prompt_key,
                    response_model=response_model,
                    transcript=section.text,
                    section_index=section.index,
                    leading_context=section.leading_context,
                    template_vars=dict(template_vars),
                )
            )
        return await self._merge_results(response_model, section_results, dict(template_vars))

    async def _generate_single(
        self,
        *,
        prompt_key: str,
        response_model: type[BaseModel],
        transcript: str,
        section_index: int | None = None,
        leading_context: str | None = None,
        template_vars: dict[str, object],
    ) -> BaseModel:
        del section_index
        system = self._prompts.get_system(prompt_key)
        user_transcript = transcript
        if leading_context:
            user_transcript = (
                "Context from the preceding section (do NOT include in output):\n"
                f"{leading_context}\n\n"
                f"Current section to process:\n{transcript}"
            )
        user = self._prompts.get_user(prompt_key, transcript=user_transcript, **template_vars)
        turn = await self._ai_client.run(
            messages=(
                ChatMessage(role="system", content=system),
                ChatMessage(role="user", content=user),
            ),
            response_format=response_model,
            temperature=self._temperature,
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

    async def _merge_results(
        self,
        response_model: type[BaseModel],
        results: list[BaseModel],
        template_vars: dict[str, object],
    ) -> BaseModel:
        if not results:
            raise ValueError("no results to merge")
        if self._result_merger is None:
            raise ValueError(
                f"multi-section result requires a merger for {response_model.__name__}"
            )
        return await self._result_merger(response_model, results, template_vars)


class SummaryGenerator:
    def __init__(
        self,
        *,
        ai_client: AIClient,
        prompts: PromptManager | None = None,
        sectioner: TranscriptSectioner | None = None,
    ) -> None:
        self._sectioner = sectioner
        self._gen = FeatureGenerator(
            ai_client=ai_client,
            prompts=prompts,
            sectioner=sectioner,
            result_merger=self._merge_results,
        )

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

    async def _merge_results(
        self,
        response_model: type[BaseModel],
        results: list[BaseModel],
        template_vars: dict[str, object],
    ) -> BaseModel:
        if response_model is not SummaryModelOutput:
            raise ValueError("summary merger received an unexpected response model")
        current = [result for result in results if isinstance(result, SummaryModelOutput)]
        if len(current) != len(results):
            raise ValueError("summary merger received an unexpected result")
        style = str(template_vars.get("style", SummaryMode.SHORT.value))

        # Reduce section summaries repeatedly. Each reducer input is sectioned
        # through the same effective token budget, so even 18-hour transcripts
        # never create an unbounded final prompt.
        for _ in range(8):
            summary_text = "\n\n".join(result.text.strip() for result in current if result.text.strip())
            if not summary_text:
                return SummaryModelOutput(text="")
            section_texts = (
                [section.text for section in self._sectioner.split(summary_text)]
                if self._sectioner
                else [summary_text]
            )
            if not section_texts:
                section_texts = [summary_text]
            reduced: list[SummaryModelOutput] = []
            for transcript in section_texts:
                output = await self._gen._generate_single(
                    prompt_key="summarize_reduce",
                    response_model=SummaryModelOutput,
                    transcript=transcript,
                    template_vars={"style": style},
                )
                if not isinstance(output, SummaryModelOutput):
                    raise ValueError("summary reducer returned an unexpected result")
                reduced.append(output)
            if len(reduced) == 1:
                return reduced[0]
            if len(reduced) >= len(current):
                raise ValueError("summary reducer did not reduce the section count")
            current = reduced
        raise ValueError("summary reducer exceeded the maximum reduction rounds")


class TasksGenerator:
    def __init__(
        self,
        *,
        ai_client: AIClient,
        prompts: PromptManager | None = None,
        sectioner: TranscriptSectioner | None = None,
    ) -> None:
        self._gen = FeatureGenerator(
            ai_client=ai_client,
            prompts=prompts,
            sectioner=sectioner,
            result_merger=_merge_tasks,
            temperature=0.0,
        )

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
        flat = [task.title for task in output.tasks]
        structured = [task.model_dump() for task in output.tasks]
        return flat, structured


class TranslationGenerator:
    def __init__(
        self,
        *,
        ai_client: AIClient,
        prompts: PromptManager | None = None,
        sectioner: TranscriptSectioner | None = None,
    ) -> None:
        self._sectioner = sectioner
        self._gen = FeatureGenerator(
            ai_client=ai_client,
            prompts=prompts,
            sectioner=sectioner,
            result_merger=self._merge_results,
        )

    async def generate(
        self, *, transcript: str, target_language: str, target_language_name: str | None = None
    ) -> TranslationModelOutput:
        result = await self._gen.generate(
            prompt_key="translate",
            response_model=TranslationModelOutput,
            transcript=transcript,
            # NOTE: ``FeatureGenerator.generate`` takes template vars as
            # var-keyword args — passing them wrapped in a dict would
            # double-nest them and break prompt rendering.
            target_language=target_language,
            target_language_name=target_language_name or target_language,
        )
        if not isinstance(result, TranslationModelOutput):
            raise ValueError(f"unexpected model output type: {type(result).__name__}")
        return result

    async def _merge_results(
        self,
        response_model: type[BaseModel],
        results: list[BaseModel],
        template_vars: dict[str, object],
    ) -> BaseModel:
        del template_vars
        if response_model is not TranslationModelOutput:
            raise ValueError("translation merger received an unexpected response model")
        translations = [result.text for result in results if isinstance(result, TranslationModelOutput)]
        if len(translations) != len(results):
            raise ValueError("translation merger received an unexpected result")
        text = self._sectioner.merge(translations) if self._sectioner else "\n\n".join(translations)
        return TranslationModelOutput(text=text)


class ChaptersGenerator:
    def __init__(
        self,
        *,
        ai_client: AIClient,
        prompts: PromptManager | None = None,
        sectioner: TranscriptSectioner | None = None,
    ) -> None:
        self._gen = FeatureGenerator(
            ai_client=ai_client,
            prompts=prompts,
            sectioner=sectioner,
            result_merger=_merge_chapters,
            temperature=0.0,
        )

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


async def _merge_tasks(
    response_model: type[BaseModel],
    results: list[BaseModel],
    template_vars: dict[str, object],
) -> BaseModel:
    del template_vars
    if response_model is not TasksModelOutput:
        raise ValueError("task merger received an unexpected response model")
    merged: list[TaskItem] = []
    seen: set[tuple[str, str]] = set()
    for result in results:
        if not isinstance(result, TasksModelOutput):
            raise ValueError("task merger received an unexpected result")
        for task in result.tasks:
            key = (task.title.casefold().strip(), (task.owner or "").casefold().strip())
            if key not in seen:
                seen.add(key)
                merged.append(task)
    return TasksModelOutput(tasks=merged)


async def _merge_chapters(
    response_model: type[BaseModel],
    results: list[BaseModel],
    template_vars: dict[str, object],
) -> BaseModel:
    del template_vars
    if response_model is not ChaptersModelOutput:
        raise ValueError("chapter merger received an unexpected response model")
    merged: list[ChapterItem] = []
    seen: set[tuple[str, str, int | None]] = set()
    for result in results:
        if not isinstance(result, ChaptersModelOutput):
            raise ValueError("chapter merger received an unexpected result")
        for chapter in result.chapters:
            key = (chapter.title.casefold().strip(), chapter.content.casefold().strip(), chapter.timestamp_sec)
            if key not in seen:
                seen.add(key)
                # Keep provider timestamps unchanged: section-local timestamps
                # cannot safely be reindexed without a time-alignment contract.
                merged.append(chapter)
    return ChaptersModelOutput(chapters=merged)
