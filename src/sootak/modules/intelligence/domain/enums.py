from enum import StrEnum


class IntelligenceOutputType(StrEnum):
    SUMMARY = "summary"
    TASKS = "tasks"
    TRANSLATION = "translation"
    CHAPTERS = "chapters"


class ChaptersMode(StrEnum):
    DEFAULT = "default"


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


TRANSLATION_LANGUAGES: dict[str, str] = {
    "en": "English",
    "fa": "فارسی",
    "ar": "العربية",
    "tr": "Türkçe",
    "fr": "Français",
    "de": "Deutsch",
    "es": "Español",
    "ru": "Русский",
    "zh": "中文",
    "ja": "日本語",
}
