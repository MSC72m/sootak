"""ASR custom dictionary and prompt-echo safeguards (Mechanisms 7 and 8)."""

from __future__ import annotations

import regex  # type: ignore[import-untyped]


_WORD_RE = regex.compile(r"[^\p{L}\p{N}\s]+")
_WHITESPACE_RE = regex.compile(r"\s+")


def build_dictionary_prompt(terms: list[str] | tuple[str, ...], *, max_chars: int = 900) -> str | None:
    """Normalize, casefold-deduplicate, and cap ASR hint terms."""
    seen: set[str] = set()
    ordered: list[str] = []
    for term in terms:
        cleaned = " ".join(str(term).split())
        if not cleaned:
            continue
        key = cleaned.casefold()
        if key in seen:
            continue
        seen.add(key)
        ordered.append(cleaned)

    prompt_terms: list[str] = []
    current_length = 0
    for term in ordered:
        separator_length = 2 if prompt_terms else 0
        if current_length + separator_length + len(term) > max_chars:
            break
        prompt_terms.append(term)
        current_length += separator_length + len(term)
    return ", ".join(prompt_terms) or None


def normalize_for_echo_filter(text: str | None) -> str:
    """Unicode-safe normalization used to compare transcript and dictionary prompt."""
    normalized = _WORD_RE.sub("", (text or "").casefold())
    return str(_WHITESPACE_RE.sub(" ", normalized)).strip()


def is_dictionary_echo(transcript: str | None, prompt: str | None) -> bool:
    """Detect prompt-only hallucinations without rejecting normal speech.

    Exact equality is always an echo. Otherwise reject only when at least 90%
    of transcript words and 70% of dictionary words overlap, matching
    OpenWhispr's conservative rules.
    """
    normalized_text = normalize_for_echo_filter(transcript)
    normalized_prompt = normalize_for_echo_filter(prompt)
    if not normalized_text or not normalized_prompt:
        return False
    if normalized_text == normalized_prompt:
        return True

    text_words = set(normalized_text.split())
    prompt_words = set(normalized_prompt.split())
    if not text_words or not prompt_words:
        return False
    overlap = len(text_words & prompt_words)
    return overlap / len(text_words) >= 0.9 and overlap / len(prompt_words) >= 0.7
