from collections.abc import AsyncIterator
import json
import logging
import time
from typing import Any, cast

from sootak.common.config import get_settings


logger = logging.getLogger(__name__)


class RedisUnavailableError(RuntimeError):
    """Redis is enabled but a backend operation failed (outage).

    Raised by :class:`RedisClient` instead of silently returning ``None`` so
    callers can distinguish "cache miss / disabled" from "Redis is down" and
    apply an explicit policy (fail-open, fallback, or fail-fast) at their own
    boundary. When Redis is *disabled*, methods keep returning ``None``.
    """


class RedisClient:
    """Generic Redis client for infrastructure primitives.

    Failure semantics: disabled -> ``None`` returns; enabled but unreachable
    -> :class:`RedisUnavailableError`. Callers that fail open must catch it
    explicitly at their adapter boundary.
    """

    def __init__(
        self,
        *,
        client: Any | None = None,
        enabled: bool | None = None,
    ) -> None:
        settings = get_settings()
        self._enabled = settings.redis_enabled if enabled is None else enabled
        self._client: Any | None = client
        self._last_warning_at: dict[str, float] = {}
        if self._enabled and self._client is None:
            try:
                from redis.asyncio import Redis
            except ImportError:  # pragma: no cover - optional dependency fallback
                self._client = None
                self._enabled = False
            else:
                self._client = Redis(
                    host=settings.redis_host,
                    port=settings.redis_port,
                    db=settings.redis_db,
                    password=(settings.redis_password or None),
                    decode_responses=True,
                )
        if client is not None:
            self._enabled = True

    @property
    def enabled(self) -> bool:
        return self._enabled and self._client is not None

    def _fail(self, operation: str, exc: Exception) -> RedisUnavailableError:
        now = time.monotonic()
        last = self._last_warning_at.get(operation, 0.0)
        if now - last >= 60.0:
            self._last_warning_at[operation] = now
            logger.warning(
                "redis operation failed",
                extra={"operation": operation, "error_type": type(exc).__name__},
            )
        return RedisUnavailableError(f"redis operation {operation!r} failed")

    async def get(self, *, key: str) -> str | None:
        if not self.enabled:
            return None
        assert self._client is not None
        try:
            return cast(str | None, await self._client.get(key))
        except Exception as exc:
            raise self._fail("get", exc) from exc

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
            raise self._fail("set", exc) from exc

    async def delete(self, *, key: str) -> int | None:
        if not self.enabled:
            return None
        assert self._client is not None
        try:
            return cast(int | None, await self._client.delete(key))
        except Exception as exc:
            raise self._fail("delete", exc) from exc

    async def incrby(self, *, key: str, amount: int = 1) -> int | None:
        if not self.enabled:
            return None
        assert self._client is not None
        try:
            return cast(int | None, await self._client.incrby(key, amount))
        except Exception as exc:
            raise self._fail("incrby", exc) from exc

    async def expire(self, *, key: str, ttl_sec: int) -> bool | None:
        if not self.enabled:
            return None
        assert self._client is not None
        try:
            return bool(await self._client.expire(key, ttl_sec))
        except Exception as exc:
            raise self._fail("expire", exc) from exc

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
            raise self._fail("eval", exc) from exc

    async def scan_iter(self, *, pattern: str) -> AsyncIterator[str]:
        """Yield keys matching ``pattern``; empty when disabled.

        Raises :class:`RedisUnavailableError` on backend failure, matching
        the other primitives. Replaces direct ``_client`` access by callers.
        """
        if not self.enabled:
            return
        assert self._client is not None
        try:
            async for key in self._client.scan_iter(match=pattern):
                yield cast(str, key)
        except Exception as exc:
            raise self._fail("scan_iter", exc) from exc

    async def get_json(self, *, key: str) -> dict[str, Any] | None:
        raw = await self.get(key=key)
        if raw is None:
            return None
        try:
            decoded = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return None
        if not isinstance(decoded, dict):
            return None
        return decoded

    async def set_json(self, *, key: str, payload: dict[str, Any], ex: int) -> bool | None:
        try:
            value = json.dumps(payload, ensure_ascii=True)
        except (TypeError, ValueError):
            return None
        return await self.set(key=key, value=value, ex=ex)
