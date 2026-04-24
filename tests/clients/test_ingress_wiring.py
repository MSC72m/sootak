from types import SimpleNamespace

from sootak.modules.clients.bale.ingress import _dispatcher, _resolve_filename


class _FakeCommandService:
    async def start(self, *, chat_id: str) -> None:
        del chat_id

    async def new(self, *, chat_id: str) -> None:
        del chat_id

    async def status(self, *, chat_id: str) -> None:
        del chat_id

    async def cancel(self, *, chat_id: str) -> None:
        del chat_id

    async def ingest_voice(
        self,
        *,
        chat_id: str,
        file_id: str,
        filename: str,
        file_size_bytes: int,
    ) -> str:
        del chat_id, file_id, filename, file_size_bytes
        return "trn_1"


def test_dispatcher_registers_handlers() -> None:
    dp = _dispatcher(_FakeCommandService())
    assert len(dp.message.handlers) >= 5
    assert len(dp.callback_query.handlers) >= 2


def test_resolve_filename_prefers_voice_then_audio_document() -> None:
    voice_msg = SimpleNamespace(
        voice=SimpleNamespace(file_unique_id="v1"),
        audio=None,
        document=None,
    )
    audio_msg = SimpleNamespace(
        voice=None,
        audio=SimpleNamespace(file_name="a.ogg", file_unique_id="a1"),
        document=None,
    )
    doc_msg = SimpleNamespace(
        voice=None,
        audio=None,
        document=SimpleNamespace(file_name="d.bin", file_unique_id="d1"),
    )

    assert _resolve_filename(voice_msg) == "voice_v1.ogg"
    assert _resolve_filename(audio_msg) == "a.ogg"
    assert _resolve_filename(doc_msg) == "d.bin"
