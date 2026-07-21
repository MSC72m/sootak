"""Task 13: ASR dependency checks and health integration primitives."""

from dataclasses import dataclass

import pytest

from sootak.platform.asr.dependencies import (
    check_ffmpeg,
    check_ffmpeg_sync,
    check_primary_asr_configuration,
    check_silero_vad_sync,
    check_whisper_cpp,
    validate_asr_runtime_dependencies,
)


@dataclass
class _Settings:
    asr_normalize_enabled: bool = True
    asr_ffmpeg_binary: str = "ffmpeg"
    asr_silero_vad_model_path: str = "models/silero-vad.onnx"
    asr_provider: str = "scribe_v2"
    asr_api_key: str = "secret"
    asr_api_base_url: str = "https://api.example.test/v1"
    asr_model: str = "scribe_v2"
    asr_whisper_cpp_enabled: bool = False
    asr_whisper_cpp_url: str = "http://127.0.0.1:8178"
    asr_whisper_cpp_timeout_sec: float = 1.0
    app_env: str = "test"


def test_ffmpeg_check_finds_real_binary() -> None:
    check = check_ffmpeg_sync("ffmpeg")
    assert check.name == "ffmpeg"
    assert check.healthy is True


def test_ffmpeg_check_reports_missing_binary() -> None:
    check = check_ffmpeg_sync("not-a-real-ffmpeg-binary")
    assert check.healthy is False
    assert "not found" in (check.detail or "")



def test_silero_check_loads_vendored_model() -> None:
    check = check_silero_vad_sync("models/silero-vad.onnx")
    assert check.name == "silero_vad"
    assert check.healthy is True

def test_startup_validation_rejects_missing_enabled_ffmpeg() -> None:
    settings = _Settings(asr_ffmpeg_binary="not-a-real-ffmpeg-binary")
    with pytest.raises(RuntimeError, match="ASR startup dependency check failed"):
        validate_asr_runtime_dependencies(settings)  # type: ignore[arg-type]


async def test_ffmpeg_disabled_is_noncritical() -> None:
    settings = _Settings(asr_normalize_enabled=False)
    check = await check_ffmpeg(settings)  # type: ignore[arg-type]
    assert check.critical is False


async def test_cloud_asr_configuration_is_reported_without_a_network_call() -> None:
    check = await check_primary_asr_configuration(_Settings())  # type: ignore[arg-type]
    assert check.name == "asr_primary"
    assert check.healthy is True
    assert check.critical is False


async def test_missing_cloud_asr_key_is_visible_but_noncritical_outside_prod() -> None:
    settings = _Settings(asr_api_key="")
    check = await check_primary_asr_configuration(settings)  # type: ignore[arg-type]
    assert check.healthy is False
    assert check.critical is False


async def test_disabled_whisper_cpp_is_reported_honestly() -> None:
    check = await check_whisper_cpp(_Settings())  # type: ignore[arg-type]
    assert check.name == "whisper_cpp"
    assert check.healthy is True
    assert check.critical is False
    assert check.detail == "disabled"
