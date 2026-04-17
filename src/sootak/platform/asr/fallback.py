from aiopathlib import AsyncPath


class FallbackAsrAdapter:
    async def transcribe_file(self, *, file_path: str, language_hint: str | None) -> str:
        path = AsyncPath(file_path)
        lang = (language_hint or "unknown").strip() or "unknown"
        return f"[fallback transcription] file={path.name} language={lang}"
