"""LLM transcript cleanup (OpenWhispr Mechanisms 10-12).

Runs a post-assembly cleanup pass over the whole transcript, sectioning it with
the shared :class:`TranscriptSectioner` so arbitrarily long recordings stay
within an effective context budget. Language-specific instructions prevent the
model from translating or over-formalizing. Any failure degrades gracefully to
the raw transcript (never blocks delivery).
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import TYPE_CHECKING

from sootak.platform.ai_client import ChatMessage, PromptManager
from sootak.platform.asr.contracts import base_language_code


if TYPE_CHECKING:
    from sootak.platform.ai_client import AIClient
    from sootak.platform.text import TranscriptSectioner


logger = logging.getLogger(__name__)


_GENERIC_INSTRUCTION = (
    "\n\nLANGUAGE CONTEXT: Keep the transcript in its original language. "
    "Do not translate it into any other language."
)
_EN_INSTRUCTION = (
    "\n\nLANGUAGE CONTEXT: The user's preferred language is English. Respond entirely "
    "in English with correct English grammar and punctuation. Do not translate."
)
_FA_INSTRUCTION = (
    "\n\nLANGUAGE CONTEXT: The user's preferred language is Persian/Farsi. The transcript "
    "may contain Persian mixed with English technical terms. Clean the Persian text using "
    "natural Persian grammar and punctuation. Preserve English technical terms, product "
    "names, acronyms, names, and code-switched words exactly as spoken unless they are "
    "obvious transcription errors. Do not translate the transcript into English."
)


def resolve_language_instruction(policy: str, language_hint: str | None) -> str:
    """Pick the cleanup language instruction from policy + hint (Mechanism 9/10)."""
    lang = policy if policy in ("fa", "en") else base_language_code(language_hint)
    if lang == "fa":
        return _FA_INSTRUCTION
    if lang == "en":
        return _EN_INSTRUCTION
    return _GENERIC_INSTRUCTION


@dataclass(frozen=True, slots=True)
class CleanupResult:
    cleaned_text: str
    applied: bool
    section_count: int
    failure: str | None = None


class TranscriptCleanupService:
    def __init__(
        self,
        *,
        ai_client: AIClient,
        sectioner: TranscriptSectioner,
        prompts: PromptManager | None = None,
        temperature: float = 0.2,
        language_policy: str = "auto",
    ) -> None:
        self._ai_client = ai_client
        self._sectioner = sectioner
        self._prompts = prompts or PromptManager()
        self._temperature = temperature
        self._language_policy = language_policy

    async def cleanup(self, *, transcript: str, language_hint: str | None) -> CleanupResult:
        raw = (transcript or "").strip()
        if not raw:
            return CleanupResult(cleaned_text="", applied=False, section_count=0)

        instruction = resolve_language_instruction(self._language_policy, language_hint)
        system_prompt = self._prompts.get_system("cleanup", language_instruction=instruction)
        sections = self._sectioner.split(raw)

        cleaned_parts: list[str] = []
        try:
            for section in sections:
                cleaned_parts.append(await self._clean_section(system_prompt, section))
        except Exception as exc:
            logger.warning(
                "transcript cleanup failed; returning raw transcript",
                extra={"error": str(exc), "section_count": len(sections)},
            )
            return CleanupResult(
                cleaned_text=raw,
                applied=False,
                section_count=len(sections),
                failure=str(exc),
            )

        merged = self._sectioner.merge(cleaned_parts)
        return CleanupResult(
            cleaned_text=merged or raw,
            applied=bool(merged),
            section_count=len(sections),
        )

    async def _clean_section(self, system_prompt: str, section) -> str:
        user_body = section.text
        if section.leading_context:
            user_body = (
                "Context from the preceding section (do NOT include it in your output):\n"
                f"{section.leading_context}\n\n"
                f"Text to clean:\n{section.text}"
            )
        user_prompt = self._prompts.get_user("cleanup", transcript=user_body)
        turn = await self._ai_client.run(
            messages=(
                ChatMessage(role="system", content=system_prompt),
                ChatMessage(role="user", content=user_prompt),
            ),
            temperature=self._temperature,
        )
        content = (turn.content or "").strip()
        # An empty model response for non-empty input is treated as a failure so
        # the caller falls back to raw rather than silently dropping text.
        if not content:
            raise ValueError("cleanup model returned empty content")
        # Content-loss guard: cleanup must polish, not paraphrase-away. A model
        # that returns far less (or nonsense bloat) than the input ships a
        # silently corrupted transcript — reject that section and let the
        # caller fall back to the raw text.
        raw_len = max(1, len(user_body.strip()))
        ratio = len(content) / raw_len
        if ratio < 0.7 or ratio > 1.4:
            raise ValueError(
                f"cleanup output length drifted from input (ratio={ratio:.2f})"
            )
        return content
