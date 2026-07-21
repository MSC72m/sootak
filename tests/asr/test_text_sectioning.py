"""Task 7+8: token counting + shared transcript sectioning."""

import pytest

from sootak.platform.text.sectioning import TranscriptSectioner
from sootak.platform.text.tokenization import (
    HeuristicTokenCounter,
    TiktokenCounter,
    build_token_counter,
)


# --------------------------- token counting -------------------------------- #


def test_heuristic_counter_basic() -> None:
    counter = HeuristicTokenCounter(chars_per_token=4.0)
    assert counter.count("") == 0
    assert counter.count("abcd") == 1
    assert counter.count("a" * 40) == 10


def test_tiktoken_counter_counts_tokens() -> None:
    try:
        counter = TiktokenCounter("cl100k_base")
    except Exception:
        pytest.skip("tiktoken encoding unavailable offline")
    n = counter.count("hello world, this is a test")
    assert n > 0
    assert counter.count("") == 0


def test_build_token_counter_defaults_to_tiktoken_or_heuristic() -> None:
    counter = build_token_counter()
    assert counter.count("some words here") > 0


def test_build_token_counter_honors_heuristic_choice() -> None:
    class _S:
        text_token_counter = "heuristic"
        text_heuristic_chars_per_token = 4.0
        text_tiktoken_encoding = "cl100k_base"

    counter = build_token_counter(_S())
    assert isinstance(counter, HeuristicTokenCounter)


# --------------------------- sectioning ------------------------------------ #


def test_short_transcript_single_section() -> None:
    sectioner = TranscriptSectioner(
        token_counter=HeuristicTokenCounter(4.0), max_tokens=1000
    )
    sections = sectioner.split("Hello there. How are you? I am fine.")
    assert len(sections) == 1
    assert "Hello there" in sections[0].text


def test_empty_transcript_no_sections() -> None:
    sectioner = TranscriptSectioner(token_counter=HeuristicTokenCounter(4.0), max_tokens=100)
    assert sectioner.split("   ") == []


def test_large_transcript_respects_budget_and_is_lossless() -> None:
    counter = HeuristicTokenCounter(4.0)
    # ~2000 short sentences => must split into many sections.
    sentences = [f"This is sentence number {i}." for i in range(2000)]
    transcript = " ".join(sentences)
    sectioner = TranscriptSectioner(token_counter=counter, max_tokens=200)

    sections = sectioner.split(transcript)
    assert len(sections) > 1
    for section in sections:
        assert section.token_count <= 200

    # Disjoint + lossless: merged word sequence equals the input word sequence.
    merged = sectioner.merge([s.text for s in sections])
    assert merged.split() == transcript.split()


def test_long_single_sentence_is_hard_split() -> None:
    counter = HeuristicTokenCounter(4.0)
    long_sentence = " ".join(["word"] * 5000)  # no sentence terminator
    sectioner = TranscriptSectioner(token_counter=counter, max_tokens=100)
    sections = sectioner.split(long_sentence)
    assert len(sections) > 1
    for section in sections:
        assert section.token_count <= 100


def test_overlap_provides_leading_context_without_duplication() -> None:
    counter = HeuristicTokenCounter(4.0)
    sentences = [f"Sentence {i} has some words in it." for i in range(400)]
    transcript = " ".join(sentences)
    sectioner = TranscriptSectioner(token_counter=counter, max_tokens=120, overlap_tokens=20)
    sections = sectioner.split(transcript)

    assert len(sections) > 1
    # Second section carries context from the first, but merge stays lossless.
    assert sections[1].leading_context != ""
    merged = sectioner.merge([s.text for s in sections])
    assert merged.split() == transcript.split()


def test_persian_sentence_boundaries() -> None:
    counter = HeuristicTokenCounter(4.0)
    transcript = "سلام دنیا؟ حال شما خوب است. من خوبم."
    sectioner = TranscriptSectioner(token_counter=counter, max_tokens=5, overlap_tokens=0)
    sections = sectioner.split(transcript)
    assert len(sections) >= 2
    merged = sectioner.merge([s.text for s in sections])
    assert merged.split() == transcript.split()
