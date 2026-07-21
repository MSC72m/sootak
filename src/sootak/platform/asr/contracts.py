"""Model-agnostic ASR provider contract."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class AsrWord:
    text: str
    start_sec: float
    end_sec: float


@dataclass(frozen=True, slots=True)
class AsrSegment:
    text: str
    start_sec: float
    end_sec: float
    words: tuple[AsrWord, ...] = ()


@dataclass(frozen=True, slots=True)
class AsrTranscriptionResult:
    text: str
    provider: str
    model: str
    latency_ms: float
    dictionary_prompt: str | None = None
    segments: tuple[AsrSegment, ...] = ()

    @property
    def prompt_used(self) -> bool:
        return self.dictionary_prompt is not None


class AsrAdapter(Protocol):
    async def transcribe_file(
        self,
        *,
        file_path: str,
        language_hint: str | None,
        dictionary_terms: tuple[str, ...] = (),
    ) -> AsrTranscriptionResult: ...
