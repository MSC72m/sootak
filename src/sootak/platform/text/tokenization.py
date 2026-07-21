"""Pluggable token counting (quality-first tiktoken, heuristic fallback)."""

from __future__ import annotations

import logging
import math
from typing import Protocol, runtime_checkable


logger = logging.getLogger(__name__)


@runtime_checkable
class TokenCounter(Protocol):
    def count(self, text: str) -> int: ...


class TiktokenCounter:
    """Accurate token counts for OpenAI-compatible chat/cleanup models."""

    def __init__(self, encoding_name: str = "cl100k_base") -> None:
        import tiktoken

        self._encoding = tiktoken.get_encoding(encoding_name)

    def count(self, text: str) -> int:
        if not text:
            return 0
        return len(self._encoding.encode(text))


class HeuristicTokenCounter:
    """Dependency-free approximation (~chars/ratio); used when tiktoken is unavailable."""

    def __init__(self, chars_per_token: float = 4.0) -> None:
        self._chars_per_token = max(1.0, chars_per_token)

    def count(self, text: str) -> int:
        if not text:
            return 0
        return int(math.ceil(len(text) / self._chars_per_token))


def build_token_counter(settings: object | None = None) -> TokenCounter:
    """Build the configured token counter, degrading to heuristic on failure."""
    if settings is None:
        from sootak.common.config import get_settings

        settings = get_settings()

    choice = getattr(settings, "text_token_counter", "tiktoken")
    chars_per_token = getattr(settings, "text_heuristic_chars_per_token", 4.0)
    if choice == "tiktoken":
        try:
            return TiktokenCounter(getattr(settings, "text_tiktoken_encoding", "cl100k_base"))
        except Exception as exc:
            logger.warning(
                "tiktoken unavailable; falling back to heuristic token counter",
                extra={"error": str(exc)},
            )
            return HeuristicTokenCounter(chars_per_token)
    return HeuristicTokenCounter(chars_per_token)
