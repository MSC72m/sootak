"""Characterization tests for the extracted quality-guard helpers.

``_transcribe_with_quality_guard`` has no direct unit coverage; these tests
pin the pure helper outputs (metadata shape, language precedence, outcome
key order) so the extraction cannot silently drift.
"""

from sootak.modules.transcription.application.worker_services import TranscribeChunkWorkerService
from sootak.platform.asr.contracts import AsrSegment, AsrTranscriptionResult, AsrWord


def _result(**overrides: object) -> AsrTranscriptionResult:
    kwargs: dict[str, object] = {
        "text": "raw text",
        "provider": "openai",
        "model": "whisper-1",
        "latency_ms": 12.5,
    }
    kwargs.update(overrides)
    return AsrTranscriptionResult(**kwargs)  # type: ignore[arg-type]


def test_asr_metadata_language_precedence_and_char_count() -> None:
    svc = TranscribeChunkWorkerService

    with_lang = svc._asr_metadata(_result(language="en"), "normalized text", "fa")
    assert with_lang["language"] == "en"

    hinted = svc._asr_metadata(_result(), "abc", "fa")
    assert hinted["language"] == "fa"
    # char_count derives from the normalized text, not the raw ASR text.
    assert hinted["char_count"] == 3

    auto = svc._asr_metadata(_result(text="longer raw text"), "x", None)
    assert auto["language"] == "auto"
    assert auto["char_count"] == 1
    assert auto["provider"] == "openai"
    assert auto["prompt_used"] is False
    assert "segments" not in auto


def test_asr_metadata_includes_segments_and_words() -> None:
    result = _result(
        segments=(
            AsrSegment(
                text="hello world",
                start_sec=0.0,
                end_sec=1.0,
                words=(AsrWord(text="hello", start_sec=0.0, end_sec=0.5),),
            ),
        ),
        dictionary_prompt="terms",
    )

    metadata = TranscribeChunkWorkerService._asr_metadata(result, "hello world", None)

    assert metadata["prompt_used"] is True
    assert metadata["segments"] == [
        {
            "text": "hello world",
            "start_sec": 0.0,
            "end_sec": 1.0,
            "words": [{"text": "hello", "start_sec": 0.0, "end_sec": 0.5}],
        }
    ]


def test_outcome_shape_and_key_order() -> None:
    gate: dict[str, object] = {"decision": "disabled"}
    asr: dict[str, object] = {"provider": "openai"}

    outcome = TranscribeChunkWorkerService._outcome("", gate, asr, dictionary_echo=True)

    assert outcome.transcript_raw == ""
    assert list(outcome.quality_metadata) == ["speech_gate", "asr", "postprocessing"]
    assert outcome.quality_metadata["speech_gate"] is gate
    assert outcome.quality_metadata["asr"] is asr
    assert outcome.quality_metadata["postprocessing"] == {"dictionary_echo": True}

    ok = TranscribeChunkWorkerService._outcome("text", gate, asr, dictionary_echo=False)
    assert ok.transcript_raw == "text"
    assert ok.quality_metadata["postprocessing"] == {"dictionary_echo": False}
