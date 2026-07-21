"""Task 14: whisper.cpp HTTP adapter and explicit media-normalization seam."""

from dataclasses import dataclass
import wave

import httpx
import numpy as np
import pytest

from sootak.modules.audio_chunking.media import NormalizedWav, normalize_media_to_wav
from sootak.platform.asr.whisper_cpp import WhisperCppAsrAdapter


@dataclass
class _Settings:
    asr_whisper_cpp_enabled: bool = True
    asr_whisper_cpp_url: str = "http://whisper.test:8178"
    asr_whisper_cpp_model: str = "ggml-large-v3-turbo.bin"
    asr_whisper_cpp_timeout_sec: float = 5.0
    asr_dictionary_prompt_max_chars: int = 900


def _wav(path: str) -> None:
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(np.zeros(1600, dtype=np.int16).tobytes())


async def test_whisper_cpp_posts_inference_with_auto_language(tmp_path, monkeypatch) -> None:
    import sootak.platform.asr.whisper_cpp as module

    monkeypatch.setattr(module, "get_settings", lambda: _Settings())
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        body = request.content.decode("utf-8", errors="replace")
        captured["body"] = body
        return httpx.Response(200, json={"text": "  hello world  "})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        path = str(tmp_path / "chunk.wav")
        _wav(path)
        adapter = WhisperCppAsrAdapter(client=client)
        result = await adapter.transcribe_file(file_path=path, language_hint="auto")
        assert result.text == "hello world"
        assert result.provider == "whisper_cpp"
    finally:
        await client.aclose()

    assert captured["url"] == "http://whisper.test:8178/inference"
    assert 'name="language"' in str(captured["body"])
    assert "auto" in str(captured["body"])
    assert 'name="response_format"' in str(captured["body"])


async def test_whisper_cpp_maps_transport_error_to_retryable_oserror(tmp_path, monkeypatch) -> None:
    import sootak.platform.asr.whisper_cpp as module

    monkeypatch.setattr(module, "get_settings", lambda: _Settings())
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: (_ for _ in ()).throw(httpx.ConnectError("down")))
    )
    try:
        path = str(tmp_path / "chunk.wav")
        _wav(path)
        with pytest.raises(OSError):
            await WhisperCppAsrAdapter(client=client).transcribe_file(
                file_path=path, language_hint="fa"
            )
    finally:
        await client.aclose()


def test_media_normalization_seam_extracts_audio_from_supported_media(tmp_path) -> None:
    source = str(tmp_path / "source.wav")
    output = str(tmp_path / "normalized.wav")
    _wav(source)
    normalized = normalize_media_to_wav(source, output_path=output)
    assert normalized == output
    reader = NormalizedWav(normalized)
    assert reader.sample_rate == 16000
    assert reader.channels == 1
