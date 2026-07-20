from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from sootak.modules.intelligence.domain.enums import (
    TRANSLATION_LANGUAGES,
    ChaptersMode,
    IntelligenceOutputType,
    IntelligenceRunSource,
    IntelligenceRunStatus,
)


# ─── Model output schemas (used by AI to produce structured output) ───

class SummaryModelOutput(BaseModel):
    text: str


class TaskItem(BaseModel):
    title: str
    owner: str | None = None
    due_text: str | None = None
    priority: str = "normal"
    source_context: str | None = None
    status: str = "open"


class TasksModelOutput(BaseModel):
    tasks: list[TaskItem]


class TranslationModelOutput(BaseModel):
    text: str


class ChapterItem(BaseModel):
    title: str
    content: str
    timestamp_sec: int | None = None


class ChaptersModelOutput(BaseModel):
    chapters: list[ChapterItem]


# ─── API request schemas ───

class CreateSummaryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    style: Literal["short", "detailed"] = "short"
    source: IntelligenceRunSource = IntelligenceRunSource.API


class CreateTasksRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: IntelligenceRunSource = IntelligenceRunSource.API


class CreateTranslationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_language: str = "en"
    source: IntelligenceRunSource = IntelligenceRunSource.API


class CreateChaptersRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: IntelligenceRunSource = IntelligenceRunSource.MINIAPP


# ─── API response schemas ───

class CreateSummaryResponse(BaseModel):
    ai_run_id: str
    transcription_id: str
    output_type: Literal["summary"]
    style: Literal["short", "detailed"]
    status: IntelligenceRunStatus
    result_url: str


class CreateTasksResponse(BaseModel):
    ai_run_id: str
    transcription_id: str
    output_type: Literal["tasks"]
    mode: Literal["default"]
    status: IntelligenceRunStatus
    result_url: str


class CreateTranslationResponse(BaseModel):
    ai_run_id: str
    transcription_id: str
    output_type: Literal["translation"]
    target_language: str
    status: IntelligenceRunStatus
    result_url: str


class SummaryResultResponse(BaseModel):
    ai_run_id: str
    transcription_id: str
    output_type: Literal["summary"]
    style: Literal["short", "detailed"]
    status: IntelligenceRunStatus
    text: str | None
    error_code: str | None = None
    error_message: str | None = None
    created_at: datetime
    completed_at: datetime | None


class TasksResultResponse(BaseModel):
    ai_run_id: str
    transcription_id: str
    output_type: Literal["tasks"]
    mode: Literal["default"]
    status: IntelligenceRunStatus
    tasks: list[str] | None
    text: str | None
    error_code: str | None = None
    error_message: str | None = None
    created_at: datetime
    completed_at: datetime | None


class TranslationResultResponse(BaseModel):
    ai_run_id: str
    transcription_id: str
    output_type: Literal["translation"]
    target_language: str
    status: IntelligenceRunStatus
    text: str | None
    error_code: str | None = None
    error_message: str | None = None
    created_at: datetime
    completed_at: datetime | None


class CreateChaptersResponse(BaseModel):
    ai_run_id: str
    transcription_id: str
    output_type: Literal["chapters"]
    mode: Literal["default"]
    status: IntelligenceRunStatus
    result_url: str


class ChaptersResultResponse(BaseModel):
    ai_run_id: str
    transcription_id: str
    output_type: Literal["chapters"]
    mode: Literal["default"]
    status: IntelligenceRunStatus
    chapters: list[ChapterItem] | None = None
    text: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    created_at: datetime
    completed_at: datetime | None


# ─── Feature config registry ───

AIFeatureConfig = dict[str, object]

_FEATURE_REGISTRY: dict[IntelligenceOutputType, AIFeatureConfig] = {
    IntelligenceOutputType.SUMMARY: {
        "output_type": IntelligenceOutputType.SUMMARY,
        "prompt_key": "summarize",
        "billing_feature": "summary",
        "mode_label": "style",
        "supported_modes": ["short", "detailed"],
        "default_mode": "short",
        "result_url_template": "/v1/transcriptions/{transcription_id}/summary?style={mode}",
    },
    IntelligenceOutputType.TASKS: {
        "output_type": IntelligenceOutputType.TASKS,
        "prompt_key": "tasks",
        "billing_feature": "tasks",
        "mode_label": "mode",
        "supported_modes": ["default"],
        "default_mode": "default",
        "result_url_template": "/v1/transcriptions/{transcription_id}/tasks",
    },
    IntelligenceOutputType.TRANSLATION: {
        "output_type": IntelligenceOutputType.TRANSLATION,
        "prompt_key": "translate",
        "billing_feature": "translation",
        "mode_label": "target_language",
        "supported_modes": list(TRANSLATION_LANGUAGES.keys()),
        "default_mode": "en",
        "result_url_template": "/v1/transcriptions/{transcription_id}/translation?target_language={mode}",
    },
    IntelligenceOutputType.CHAPTERS: {
        "output_type": IntelligenceOutputType.CHAPTERS,
        "prompt_key": "chapters",
        "billing_feature": "chapters",
        "mode_label": "mode",
        "supported_modes": ["default"],
        "default_mode": "default",
        "result_url_template": "/v1/transcriptions/{transcription_id}/chapters",
    },
}


def get_feature_config(output_type: IntelligenceOutputType) -> AIFeatureConfig:
    config = _FEATURE_REGISTRY.get(output_type)
    if config is None:
        raise ValueError(f"unsupported intelligence output type: {output_type}")
    return config
