from sootak.platform.asr.dictionary import (
    build_dictionary_prompt,
    is_dictionary_echo,
    normalize_for_echo_filter,
)


def test_dictionary_prompt_deduplicates_normalizes_and_caps() -> None:
    prompt = build_dictionary_prompt(
        ("  OpenAI  ", "openai", "Sootak", "", "multi   word"), max_chars=20
    )
    assert prompt == "OpenAI, Sootak"


def test_dictionary_echo_handles_exact_near_and_unrelated_text() -> None:
    prompt = "OpenAI, Sootak, PostgreSQL"
    assert is_dictionary_echo("openai sootak postgresql", prompt) is True
    assert is_dictionary_echo("Sootak OpenAI PostgreSQL", prompt) is True
    assert is_dictionary_echo("We use Sootak with OpenAI for the meeting", prompt) is False


def test_dictionary_echo_supports_persian_unicode_terms() -> None:
    prompt = "سوتک، پردازش گفتار"
    assert normalize_for_echo_filter("سوتک! پردازش گفتار") == "سوتک پردازش گفتار"
    assert is_dictionary_echo("پردازش گفتار سوتک", prompt) is True
