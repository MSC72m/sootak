from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from sootak.modules.intelligence.domain.enums import IntelligenceRunSource, IntelligenceRunStatus


class CreateSummaryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    style: Literal["short", "detailed"] = "short"
    source: IntelligenceRunSource = IntelligenceRunSource.API


class CreateSummaryResponse(BaseModel):
    ai_run_id: str
    transcription_id: str
    output_type: Literal["summary"]
    style: Literal["short", "detailed"]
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


class SummaryModelOutput(BaseModel):
    text: str


class CreateTasksRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: IntelligenceRunSource = IntelligenceRunSource.API


class CreateTasksResponse(BaseModel):
    ai_run_id: str
    transcription_id: str
    output_type: Literal["tasks"]
    mode: Literal["default"]
    status: IntelligenceRunStatus
    result_url: str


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


class TasksModelOutput(BaseModel):
    tasks: list[str]
