"""Shared, model-agnostic text utilities (token counting + transcript sectioning).

Used by both the ASR cleanup stage and the intelligence features so a 15-second
clip and an 18-hour recording travel the exact same, context-safe path.
"""

from sootak.platform.text.sectioning import TranscriptSection, TranscriptSectioner
from sootak.platform.text.tokenization import (
    HeuristicTokenCounter,
    TiktokenCounter,
    TokenCounter,
    build_token_counter,
)


__all__ = [
    "HeuristicTokenCounter",
    "TiktokenCounter",
    "TokenCounter",
    "TranscriptSection",
    "TranscriptSectioner",
    "build_token_counter",
]
