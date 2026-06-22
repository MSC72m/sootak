from sootak.modules.intelligence.application.schemas import SummaryModelOutput, TasksModelOutput
from sootak.modules.intelligence.domain.enums import SummaryMode
from sootak.platform.ai_client import AIClient, ChatMessage, PromptManager


class SummaryGenerator:
    def __init__(self, *, ai_client: AIClient, prompts: PromptManager | None = None) -> None:
        self._ai_client = ai_client
        self._prompts = prompts or PromptManager()

    async def generate(self, *, transcript: str, mode: SummaryMode) -> SummaryModelOutput:
        system_prompt = self._prompts.get_system("summarize")
        user_prompt = self._prompts.get_user(
            "summarize",
            transcript=transcript,
            style=mode.value,
        )
        turn = await self._ai_client.run(
            messages=(
                ChatMessage(role="system", content=system_prompt),
                ChatMessage(role="user", content=user_prompt),
            ),
            response_format=SummaryModelOutput,
        )
        if turn.content is None:
            raise ValueError("model returned no summary content")
        return SummaryModelOutput.model_validate_json(turn.content.strip())


class TasksGenerator:
    def __init__(self, *, ai_client: AIClient, prompts: PromptManager | None = None) -> None:
        self._ai_client = ai_client
        self._prompts = prompts or PromptManager()

    async def generate(self, *, transcript: str) -> TasksModelOutput:
        system_prompt = self._prompts.get_system("tasks")
        user_prompt = self._prompts.get_user("tasks", transcript=transcript)
        turn = await self._ai_client.run(
            messages=(
                ChatMessage(role="system", content=system_prompt),
                ChatMessage(role="user", content=user_prompt),
            ),
            response_format=TasksModelOutput,
        )
        if turn.content is None:
            raise ValueError("model returned no tasks content")
        return TasksModelOutput.model_validate_json(turn.content.strip())
