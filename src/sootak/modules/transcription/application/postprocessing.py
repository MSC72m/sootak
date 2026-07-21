"""Post-ASR dictation routing and snippet expansion (Mechanisms 14 and 16)."""

from __future__ import annotations

import json

import regex  # type: ignore[import-untyped]


class DictationRoute:
    AGENT = "agent"
    CLEANUP = "cleanup"
    SKIP = "skip"


def resolve_dictation_route(
    *, cleanup_enabled: bool, agent_enabled: bool, agent_invoked: bool
) -> str:
    """Route ordinary dictation safely; agent execution is opt-in only."""
    if agent_enabled and agent_invoked:
        return DictationRoute.AGENT
    if cleanup_enabled:
        return DictationRoute.CLEANUP
    return DictationRoute.SKIP


def parse_snippets(raw_json: str) -> list[tuple[str, str]]:
    """Parse config JSON into validated ``(trigger, replacement)`` pairs."""
    try:
        parsed = json.loads(raw_json or "{}")
    except json.JSONDecodeError:
        return []
    if not isinstance(parsed, dict):
        return []
    snippets: list[tuple[str, str]] = []
    for trigger, replacement in parsed.items():
        cleaned = " ".join(str(trigger).split())
        if cleaned and isinstance(replacement, str):
            snippets.append((cleaned, replacement))
    return sorted(snippets, key=lambda item: len(item[0]), reverse=True)


def expand_snippets(text: str, snippets: list[tuple[str, str]]) -> str:
    """Replace complete spoken triggers after cleanup, longest first."""
    result = text
    for trigger, replacement in snippets:
        pattern = regex.compile(
            rf"(?<!\p{{L}}){regex.escape(trigger)}(?!\p{{L}})", regex.IGNORECASE
        )
        result = pattern.sub(replacement, result)
    return result


def agent_invoked(transcript: str, agent_name: str) -> bool:
    """Conservative exact-prefix agent invocation detector.

    Fuzzy command execution is intentionally not enabled: executing noisy ASR
    output as instructions is unsafe. The feature remains opt-in and callers
    can attach an explicit agent service later.
    """
    normalized_name = " ".join(agent_name.split()).casefold()
    if not normalized_name:
        return False
    normalized_text = " ".join(transcript.split()).casefold()
    return normalized_text.startswith((f"{normalized_name},", f"hey {normalized_name}"))
