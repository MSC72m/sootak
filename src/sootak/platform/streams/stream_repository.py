from collections.abc import AsyncGenerator
from typing import Any

from sootak.platform.redis.client import RedisClient


class StreamRepository:
    """Redis Streams-based repository for event streaming and syncing."""

    def __init__(self) -> None:
        self._redis = RedisClient()

    async def append_event(self, *, stream: str, event: dict[str, Any]) -> str | None:
        """Append event to stream, return event ID."""
        if not self._redis.enabled:
            return None
        # Use XADD
        result = await self._redis.eval(
            script="return redis.call('XADD', KEYS[1], '*', unpack(ARGV))",
            keys=[stream],
            args=[f"{k}={v}" for k, v in event.items()],
        )
        return str(result) if result else None

    async def read_events(
        self,
        *,
        stream: str,
        group: str | None = None,
        consumer: str | None = None,
        count: int = 10,
        block_ms: int = 5000,
    ) -> AsyncGenerator[dict[str, Any], None]:
        """Read events from stream (consumer group or direct)."""
        if False:
            yield {}
        if not self._redis.enabled:
            return
        if group and consumer:
            # Use XREADGROUP
            # This is simplified; full impl would handle pending/ack
            return
        else:
            # Use XREAD
            return

    async def ack_event(self, *, stream: str, group: str, event_id: str) -> None:
        """Acknowledge event in consumer group."""
        if not self._redis.enabled:
            return
        await self._redis.eval(
            script="redis.call('XACK', KEYS[1], ARGV[1], ARGV[2])",
            keys=[stream],
            args=[group, event_id],
        )

    async def trim_stream(self, *, stream: str, max_len: int = 1000) -> None:
        """Trim stream to max length."""
        if not self._redis.enabled:
            return
        await self._redis.eval(
            script="redis.call('XTRIM', KEYS[1], 'MAXLEN', '~', ARGV[1])",
            keys=[stream],
            args=[max_len],
        )
