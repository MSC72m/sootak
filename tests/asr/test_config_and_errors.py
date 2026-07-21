"""Task 1: config foundation + structured error codes for the ASR quality pipeline."""

from sootak.common.config import Settings
from sootak.modules.transcription.domain.failures import FailureCause


def test_media_normalization_defaults() -> None:
    settings = Settings()
    assert settings.asr_normalize_enabled is True
    assert settings.asr_normalize_sample_rate == 16000
    assert settings.asr_normalize_channels == 1
    assert settings.asr_ffmpeg_binary == "ffmpeg"
    assert settings.asr_wav_scan_window_bytes > 0


def test_speech_gate_defaults_mirror_openwhispr() -> None:
    settings = Settings()
    assert settings.asr_speech_gate_enabled is True
    assert settings.asr_speech_gate_window_ms == 100
    assert settings.asr_speech_gate_silence_rms == 0.002
    assert settings.asr_speech_gate_window_rms == 0.003
    assert settings.asr_speech_gate_window_peak == 0.02
    assert settings.asr_speech_gate_strong_rms == 0.006


def test_silero_vad_and_provider_defaults() -> None:
    settings = Settings()
    assert settings.asr_silero_vad_model_path == "models/silero-vad.onnx"
    assert settings.asr_silero_vad_threshold == 0.50
    assert settings.asr_forced_split_overlap_sec == 0.75
    assert settings.asr_secondary_provider == "openai_whisper"
    assert settings.asr_secondary_model == "whisper-1"
    assert settings.asr_whisper_cpp_enabled is False


def test_cleanup_and_sectioning_defaults() -> None:
    settings = Settings()
    assert settings.asr_cleanup_enabled is True
    assert settings.asr_cleanup_language_policy == "auto"
    assert settings.text_token_counter == "tiktoken"
    # Effective context intentionally far below model max for output quality.
    assert 0 < settings.text_section_max_tokens <= 70000
    assert settings.text_section_overlap_tokens >= 0
    assert settings.text_heuristic_chars_per_token > 0


def test_structured_failure_causes_present() -> None:
    for name in ("NO_AUDIO", "INSUFFICIENT_SPEECH", "ASR_FAILED", "CLEANUP_FAILED"):
        assert hasattr(FailureCause, name)
    assert FailureCause.NO_AUDIO.value == "no_audio"
    assert FailureCause.INSUFFICIENT_SPEECH.value == "insufficient_speech"
    assert FailureCause.ASR_FAILED.value == "asr_failed"
    assert FailureCause.CLEANUP_FAILED.value == "cleanup_failed"
