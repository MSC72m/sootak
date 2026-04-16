from typing import Protocol


class AsrAdapter(Protocol):
    async def transcribe_file(self, *, file_path: str, language_hint: str | None) -> str: ...
