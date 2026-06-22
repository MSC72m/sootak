from enum import StrEnum


class IntelligenceOutputType(StrEnum):
    SUMMARY = "summary"
    TASKS = "tasks"


class IntelligenceRunStatus(StrEnum):
    QUEUED = "queued"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELED = "canceled"


class IntelligenceRunSource(StrEnum):
    API = "api"
    CHATBOT = "chatbot"
    MINIAPP = "miniapp"


class SummaryMode(StrEnum):
    SHORT = "short"
    DETAILED = "detailed"


class TasksMode(StrEnum):
    DEFAULT = "default"
