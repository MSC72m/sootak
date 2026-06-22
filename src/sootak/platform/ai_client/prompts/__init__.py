from __future__ import annotations

from pathlib import Path
from typing import Any


class PromptNotFoundError(KeyError):
    pass


class PromptManager:
    def __init__(self, templates_dir: Path | str | None = None) -> None:
        if templates_dir is None:
            templates_dir = Path(__file__).parent / "templates"
        self._dir = Path(templates_dir)
        self._cache: dict[str, str] = {}

    def get(self, name: str, **kwargs: Any) -> str:
        template = self._load(name)
        if kwargs:
            return template.format(**kwargs)
        return template

    def get_system(self, name: str, **kwargs: Any) -> str:
        return self.get(f"system/{name}", **kwargs)

    def get_user(self, name: str, **kwargs: Any) -> str:
        return self.get(f"user/{name}", **kwargs)

    def exists(self, name: str) -> bool:
        return self._resolve(name).exists()

    def _load(self, name: str) -> str:
        if name in self._cache:
            return self._cache[name]

        path = self._resolve(name)
        if not path.exists():
            raise PromptNotFoundError(f"Prompt template not found: {name} ({path})")

        text = path.read_text(encoding="utf-8").strip()
        self._cache[name] = text
        return text

    def _resolve(self, name: str) -> Path:
        if name.endswith(".md"):
            return self._dir / name
        return self._dir / f"{name}.md"

    def clear_cache(self) -> None:
        self._cache.clear()
