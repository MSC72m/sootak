import json
import logging
import time
from typing import Any, cast

from sootak.common.config import get_settings


logger = logging.getLogger(__name__)


class RedisClient:
    """Generic Redis client for infrastructure primitives."""

    def __init__(self) -> None:
        settings = get_settings()
        self._enabled = settings.redis_enabled
        self._client: Any | None = None
        self._last_warning_at: dict[str, float] = {}
        if self._enabled:
            try:
                from redis.asyncio import Redis
            except ImportError:  # pragma: no cover - optional dependency fallback
                self._client = None
            else:
                self._client = Redis(
                    host=settings.redis_host,
                    port=settings.redis_port,
                    db=settings.redis_db,
                    password=(settings.redis_password or None),
                    decode_responses=True,
                )

    @property
    def enabled(self) -> bool:
        return self._enabled and self._client is not None

    def _warn(self, operation: str, exc: Exception) -> None:
        now = time.monotonic()
        last = self._last_warning_at.get(operation, 0.0)
        if now - last < 60.0:
            return
        self._last_warning_at[operation] = now
        logger.warning(
            "redis operation failed",
            extra={"operation": operation, "error_type": type(exc).__name__},
        )

    async def get(self, *, key: str) -> str | None:
        if not self.enabled:
            return None
        assert self._client is not None
        try:
            return cast(str | None, await self._client.get(key))
        except Exception as exc:
            self._warn("get", exc)
            return None

    async def set(
        self,
        *,
        key: str,
        value: str,
        ex: int | None = None,
        nx: bool = False,
        xx: bool = False,
    ) -> bool | None:
        if not self.enabled:
            return None
        assert self._client is not None
        try:
            return bool(await self._client.set(key, value, ex=ex, nx=nx, xx=xx))
        except Exception as exc:
            self._warn("set", exc)
            return None

    async def delete(self, *, key: str) -> int | None:
        if not self.enabled:
            return None
        assert self._client is not None
        try:
            return cast(int | None, await self._client.delete(key))
        except Exception as exc:
            self._warn("delete", exc)
            return None

    async def incrby(self, *, key: str, amount: int = 1) -> int | None:
        if not self.enabled:
            return None
        assert self._client is not None
        try:
            return cast(int | None, await self._client.incrby(key, amount))
        except Exception as exc:
            self._warn("incrby", exc)
            return None

    async def expire(self, *, key: str, ttl_sec: int) -> bool | None:
        if not self.enabled:
            return None
        assert self._client is not None
        try:
            return bool(await self._client.expire(key, ttl_sec))
        except Exception as exc:
            self._warn("expire", exc)
            return None

    async def eval(
        self,
        *,
        script: str,
        keys: list[str],
        args: list[Any],
    ) -> Any:
        if not self.enabled:
            return None
        assert self._client is not None
        try:
            return await self._client.eval(script, len(keys), *(keys + args))
        except Exception as exc:
            self._warn("eval", exc)
            return None

    # Optional: add json helpers if generic serialization is needed elsewhere
    async def get_json(self, *, key: str) -> dict[str, Any] | None:
        raw = await self.get(key=key)
        if raw is None:
            return None
        try:
            decoded = json.loads(raw)
            if not isinstance(decoded, dict):
                return None
            return decoded
        except (json.JSONDecodeError, TypeError):
            return None

    async def set_json(self, *, key: str, payload: dict[str, Any], ex: int) -> bool | None:
        try:
            value = json.dumps(payload, ensure_ascii=True)
        except (TypeError, ValueError):
            return None
        return await self.set(key=key, value=value, ex=ex)
