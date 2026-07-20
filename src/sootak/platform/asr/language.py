"""Forced-language / auto-detection helpers (OpenWhispr Mechanism 9).

Normalizes locale-style language hints into base ASR language codes. ``auto``
(or an empty hint) maps to ``None`` so the provider auto-detects, mirroring
OpenWhispr's ``getBaseLanguageCode``.
"""

from __future__ import annotations


def base_language_code(language: str | None) -> str | None:
    """Return a base language code, or ``None`` for auto/unknown.

    Examples: ``en-US`` -> ``en``, ``zh-CN`` -> ``zh``, ``fa`` -> ``fa``,
    ``auto`` -> ``None``.
    """
    if not language:
        return None
    lang = language.strip()
    if not lang or lang.lower() == "auto":
        return None
    if lang.lower().startswith("zh"):
        return "zh"
    return lang.split("-")[0].lower()
