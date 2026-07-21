"""ASR runtime dependency checks (OpenWhispr Mechanism 21).

The checks are deliberately local and side-effect free: FFmpeg is verified at
startup because normalization cannot run without it; cloud ASR is reported as a
configuration status (never probed with user audio); an enabled whisper.cpp
sidecar is probed with a harmless HTTP GET.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import shutil
import subprocess
from typing import TYPE_CHECKING

import httpx

from sootak.modules.audio_chunking.silero import SileroVadModelError, validate_silero_model


if TYPE_CHECKING:
    from sootak.common.config import Settings


@dataclass(frozen=True, slots=True)
class AsrDependencyCheck:
    name: str
    healthy: bool
    detail: str | None = None
    critical: bool = True


def check_ffmpeg_sync(binary: str) -> AsrDependencyCheck:
    """Verify that the configured FFmpeg executable is present and executable."""
    resolved = shutil.which(binary)
    if resolved is None:
        return AsrDependencyCheck(
            name="ffmpeg",
            healthy=False,
            detail=f"binary not found: {binary!r}",
        )
    try:
        completed = subprocess.run(
            [resolved, "-version"],
            capture_output=True,
            check=False,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return AsrDependencyCheck(
            name="ffmpeg",
            healthy=False,
            detail=f"unusable: {type(exc).__name__}",
        )
    if completed.returncode != 0:
        return AsrDependencyCheck(
            name="ffmpeg",
            healthy=False,
            detail=f"-version exited {completed.returncode}",
        )
    first_line = completed.stdout.decode("utf-8", errors="replace").splitlines()
    return AsrDependencyCheck(
        name="ffmpeg",
        healthy=True,
        detail=first_line[0][:160] if first_line else resolved,
    )


def check_silero_vad_sync(model_path: str) -> AsrDependencyCheck:
    """Verify the mandatory Silero ONNX model can be loaded locally."""
    try:
        validate_silero_model(model_path)
    except SileroVadModelError as exc:
        return AsrDependencyCheck(name="silero_vad", healthy=False, detail=str(exc))
    return AsrDependencyCheck(name="silero_vad", healthy=True, detail=model_path)


def validate_asr_runtime_dependencies(settings: Settings) -> None:
    """Fail startup when a mandatory local ASR dependency is unavailable."""
    if settings.asr_normalize_enabled:
        ffmpeg_check = check_ffmpeg_sync(settings.asr_ffmpeg_binary)
        if not ffmpeg_check.healthy:
            raise RuntimeError(f"ASR startup dependency check failed: {ffmpeg_check.detail}")
    silero_check = check_silero_vad_sync(settings.asr_silero_vad_model_path)
    if not silero_check.healthy:
        raise RuntimeError(f"ASR startup dependency check failed: {silero_check.detail}")


async def check_ffmpeg(settings: Settings) -> AsrDependencyCheck:
    """Async health wrapper around the blocking FFmpeg probe."""
    check = await asyncio.to_thread(check_ffmpeg_sync, settings.asr_ffmpeg_binary)
    if not settings.asr_normalize_enabled:
        return AsrDependencyCheck(
            name=check.name,
            healthy=check.healthy,
            detail="normalization disabled" if check.healthy else check.detail,
            critical=False,
        )
    return check



async def check_silero_vad(settings: Settings) -> AsrDependencyCheck:
    """Async readiness wrapper around the mandatory Silero model load check."""
    return await asyncio.to_thread(check_silero_vad_sync, settings.asr_silero_vad_model_path)

async def check_primary_asr_configuration(settings: Settings) -> AsrDependencyCheck:
    """Report cloud-provider configuration without sending an external request."""
    provider = settings.asr_provider
    if provider == "whisper_cpp":
        return AsrDependencyCheck(
            name="asr_primary",
            healthy=settings.asr_whisper_cpp_enabled,
            detail="whisper.cpp selected; see whisper_cpp health",
            critical=settings.app_env == "prod",
        )
    configured = bool(settings.asr_api_key.strip() and settings.asr_api_base_url.strip())
    return AsrDependencyCheck(
        name="asr_primary",
        healthy=configured,
        detail=f"provider={provider}, model={settings.asr_model}",
        # Missing cloud configuration should be visible but does not make the
        # HTTP API unavailable in dev/test where workers may not be enabled.
        critical=settings.app_env == "prod",
    )


async def check_whisper_cpp(settings: Settings) -> AsrDependencyCheck:
    """Probe an enabled whisper.cpp sidecar without submitting any media."""
    if not settings.asr_whisper_cpp_enabled:
        return AsrDependencyCheck(
            name="whisper_cpp",
            healthy=True,
            detail="disabled",
            critical=False,
        )
    url = settings.asr_whisper_cpp_url.rstrip("/") + "/"
    try:
        timeout = httpx.Timeout(min(10.0, max(1.0, settings.asr_whisper_cpp_timeout_sec)))
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.get(url)
    except httpx.HTTPError as exc:
        return AsrDependencyCheck(
            name="whisper_cpp",
            healthy=False,
            detail=f"unreachable: {type(exc).__name__}",
        )
    # Some whisper-server versions expose no GET route; any HTTP response shows
    # the sidecar is alive, while 5xx signals an unhealthy server.
    return AsrDependencyCheck(
        name="whisper_cpp",
        healthy=response.status_code < 500,
        detail=f"HTTP {response.status_code}",
    )
