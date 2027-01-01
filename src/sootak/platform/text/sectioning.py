"""Token-aware, pseudo-semantic transcript sectioning (OpenWhispr Mechanism 6/12).

Splits an assembled transcript into disjoint sections that each fit within a
configurable *effective* context budget (deliberately far below a model's
nominal max, because output quality degrades well before the hard limit). This
is what lets a 15-second clip and an 18-hour recording use the exact same
cleanup / intelligence path.

Design choices (KISS + lossless):
- Sections are split at sentence boundaries (Latin + Persian punctuation) so a
  sentence is never cut mid-way.
- A sentence longer than the budget is hard-split on word boundaries.
- Sections are **disjoint**: ``"".join(section.text)`` reproduces the input
  (modulo whitespace), so map-reduce reassembly never duplicates content.
- Optional ``leading_context`` carries a small overlap from the previous section
  as *context only* (not re-emitted), giving the LLM boundary awareness without
  double-cleaning text.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import TYPE_CHECKING


if TYPE_CHECKING:
    from sootak.platform.text.tokenization import TokenCounter


# Sentence terminators: Latin ``. ! ?``, Persian question mark ``؟``,
# Arabic full-stop code point, and ellipsis. Newlines also break sentences.
_SENTENCE_RE = re.compile(r"[^.!?؟۔\n]+(?:[.!?؟۔\n]+|\Z)", re.UNICODE)


@dataclass(frozen=True, slots=True)
class TranscriptSection:
    index: int
    text: str
    token_count: int
    leading_context: str = ""


class TranscriptSectioner:
    def __init__(
        self,
        *,
        token_counter: TokenCounter,
        max_tokens: int,
        overlap_tokens: int = 0,
    ) -> None:
        if max_tokens <= 0:
            raise ValueError("max_tokens must be > 0")
        self._counter = token_counter
        self._max_tokens = max_tokens
        self._overlap_tokens = max(0, overlap_tokens)

    def split(self, transcript: str) -> list[TranscriptSection]:
        text = (transcript or "").strip()
        if not text:
            return []

        units = self._atomic_units(text)
        sections: list[TranscriptSection] = []
        current: list[str] = []
        current_tokens = 0

        for unit, unit_tokens in units:
            if current and current_tokens + unit_tokens > self._max_tokens:
                sections.append(self._emit(len(sections), current, current_tokens, sections))
                current = []
                current_tokens = 0
            current.append(unit)
            current_tokens += unit_tokens

        if current:
            sections.append(self._emit(len(sections), current, current_tokens, sections))
        return sections

    def merge(self, section_texts: list[str]) -> str:
        """Reassemble (cleaned) section texts into one transcript."""
        return " ".join(part.strip() for part in section_texts if part and part.strip()).strip()

    def _emit(
        self,
        index: int,
        units: list[str],
        token_count: int,
        prior: list[TranscriptSection],
    ) -> TranscriptSection:
        text = " ".join(units).strip()
        leading = ""
        if self._overlap_tokens > 0 and prior:
            leading = self._tail_context(prior[-1].text)
        return TranscriptSection(
            index=index,
            text=text,
            token_count=token_count,
            leading_context=leading,
        )

    def _tail_context(self, previous_text: str) -> str:
        """Take trailing words of the previous section up to ``overlap_tokens``."""
        words = previous_text.split()
        tail: list[str] = []
        for word in reversed(words):
            tail.append(word)
            if self._counter.count(" ".join(reversed(tail))) >= self._overlap_tokens:
                break
        return " ".join(reversed(tail)).strip()

    def _atomic_units(self, text: str) -> list[tuple[str, int]]:
        """Yield ``(unit, token_count)`` where each unit fits within the budget."""
        units: list[tuple[str, int]] = []
        for match in _SENTENCE_RE.finditer(text):
            sentence = match.group().strip()
            if not sentence:
                continue
            tokens = self._counter.count(sentence)
            if tokens <= self._max_tokens:
                units.append((sentence, tokens))
            else:
                units.extend(self._split_long_sentence(sentence))
        return units

    def _join_count(self, words: list[str]) -> tuple[str, int]:
        joined = " ".join(words)
        return joined, self._counter.count(joined)

    def _split_long_sentence(self, sentence: str) -> list[tuple[str, int]]:
        words = sentence.split()
        parts: list[tuple[str, int]] = []
        buffer: list[str] = []
        for word in words:
            candidate = " ".join([*buffer, word])
            if buffer and self._counter.count(candidate) > self._max_tokens:
                parts.append(self._join_count(buffer))
                buffer = [word]
            else:
                buffer.append(word)
        if buffer:
            parts.append(self._join_count(buffer))
        return parts
