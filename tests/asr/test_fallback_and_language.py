"""Task 6: forced-language helper + real ASR fallback hierarchy + factory."""

import pytest

from sootak.platform.asr.contracts import AsrTranscriptionResult
from sootak.platform.asr.fallback import AllProvidersFailedError, FallbackAsrAdapter
from sootak.platform.asr.language import base_language_code


@pytest.mark.parametrize(
    ("hint", "expected"),
    [
        ("en-US", "en"),
        ("en-GB", "en"),
        ("zh-CN", "zh"),
        ("zh", "zh"),
        ("fa", "fa"),
        ("auto", None),
        ("", None),
        (None, None),
        ("  ", None),
        ("PT-BR", "pt"),
    ],
)
def test_base_language_code(hint, expected) -> None:
    assert base_language_code(hint) == expected


class _FakeAdapter:
    def __init__(self, *, provider: str, result: str | None = None, error: Exception | None = None):
        self.provider = provider
        self.model = f"{provider}-model"
        self._result = result
        self._error = error
        self.calls = 0

    async def transcribe_file(
        self,
        *,
        file_path: str,
        language_hint: str | None,
        dictionary_terms: tuple[str, ...] = (),
    ) -> AsrTranscriptionResult:
        del file_path, language_hint, dictionary_terms
        self.calls += 1
        if self._error is not None:
            raise self._error
        return AsrTranscriptionResult(
            text=self._result or "",
            provider=self.provider,
            model=self.model,
            latency_ms=1.0,
        )


async def test_fallback_returns_primary_when_it_succeeds() -> None:
    primary = _FakeAdapter(provider="scribe_v2", result="primary text")
    secondary = _FakeAdapter(provider="openai_whisper", result="secondary text")
    chain = FallbackAsrAdapter([primary, secondary])

    out = await chain.transcribe_file(file_path="x.wav", language_hint="en")
    assert out.text == "primary text"
    assert out.provider == "scribe_v2"
    assert secondary.calls == 0


async def test_fallback_uses_secondary_when_primary_fails() -> None:
    primary = _FakeAdapter(provider="scribe_v2", error=TimeoutError("boom"))
    secondary = _FakeAdapter(provider="openai_whisper", result="secondary text")
    chain = FallbackAsrAdapter([primary, secondary])

    out = await chain.transcribe_file(file_path="x.wav", language_hint="en")
    assert out.text == "secondary text"
    assert out.provider == "openai_whisper"
    assert primary.calls == 1
    assert secondary.calls == 1


async def test_fallback_reraises_last_error_type_when_all_fail() -> None:
    primary = _FakeAdapter(provider="scribe_v2", error=OSError("net"))
    secondary = _FakeAdapter(provider="openai_whisper", error=TimeoutError("slow"))
    chain = FallbackAsrAdapter([primary, secondary])

    # Last leg raised TimeoutError => worker will classify it as retryable.
    with pytest.raises(TimeoutError):
        await chain.transcribe_file(file_path="x.wav", language_hint=None)


def test_fallback_requires_adapters() -> None:
    with pytest.raises(ValueError):
        FallbackAsrAdapter([])


def test_all_providers_failed_error_symbol() -> None:
    assert issubclass(AllProvidersFailedError, RuntimeError)


def test_build_single_maps_openai_compatible_providers() -> None:
    from sootak.platform.asr.factory import _build_single
    from sootak.platform.asr.openai_api import OpenAiAsrAdapter

    scribe = _build_single("scribe_v2", "scribe_v2")
    assert isinstance(scribe, OpenAiAsrAdapter)
    assert scribe.provider == "scribe_v2"
    assert scribe.model == "scribe_v2"

    whisper = _build_single("openai_whisper", "whisper-1")
    assert isinstance(whisper, OpenAiAsrAdapter)
    assert whisper.model == "whisper-1"


def test_build_single_rejects_unknown_provider() -> None:
    from sootak.common.errors import ValidationError
    from sootak.platform.asr.factory import _build_single

    with pytest.raises(ValidationError):
        _build_single("nope", "x")

