"""Redis-backed request-rate limiter for billing entitlement checks (BUG-17).

This is the concrete :class:`~sootak.modules.billing.domain.ports.RateLimiterPort`
adapter. It implements a **fixed-window** request counter on top of the shared
platform Redis primitive (``sootak.platform.redis.client.RedisClient``), which is
an infrastructure primitive — not another feature module — so importing it here
respects the decoupling boundary (Req 9.1). Billing's application layer only ever
sees the injected port.

Design
------
* The window *bucket* is derived from an injected clock
  (:class:`~sootak.modules.billing.domain.ports.ClockPort`): ``floor(now / W)``.
  Advancing the clock past ``window_sec`` therefore selects a fresh bucket, which
  makes "the window resets" deterministically testable without sleeping.
* Each bucket key also carries a real Redis ``EXPIRE`` (set once, on the first
  hit) so counters self-clean in production even without the clock rolling over.
* Increment + expire happen in a single ``EVAL`` so concurrent requests cannot
  race between reading and writing the counter.
* When Redis is disabled or unreachable the limiter **fails open** (returns
  ``None``); billing then allows the request rather than hard-blocking traffic on
  a cache outage.
"""

from __future__ import annotations

from datetime import UTC, datetime
import logging
from typing import TYPE_CHECKING

from sootak.platform.redis.client import RedisClient, RedisUnavailableError


logger = logging.getLogger(__name__)


if TYPE_CHECKING:
    from sootak.modules.billing.domain.ports import ClockPort


# Atomic fixed-window counter. ``EXPIRE`` is applied only when the counter is
# first created (current == 1) so the key lives for exactly one window from the
# moment it opened.
_HIT_SCRIPT = """
local current = redis.call('INCR', KEYS[1])
if current == 1 then
  redis.call('EXPIRE', KEYS[1], tonumber(ARGV[1]))
end
return current
"""


class _WallClock:
    """Local UTC clock fallback (avoids importing ``sootak.common`` from billing)."""

    def now(self) -> datetime:
        return datetime.now(UTC)


class RedisRateLimiter:
    """Fixed-window request counter backed by the platform Redis client.

    Satisfies :class:`RateLimiterPort` structurally. Construct with an injected
    ``clock`` (for deterministic window boundaries under test) and, optionally, a
    pre-built :class:`RedisClient`.
    """

    _KEY_PREFIX = "billing:ratelimit"

    def __init__(
        self,
        *,
        redis_client: RedisClient | None = None,
        clock: ClockPort | None = None,
    ) -> None:
        self._redis = redis_client if redis_client is not None else RedisClient()
        self._clock: ClockPort = clock if clock is not None else _WallClock()

    def _bucket_key(self, identity: str, window_sec: int) -> str:
        bucket = int(self._clock.now().timestamp()) // window_sec
        return f"{self._KEY_PREFIX}:{identity}:{window_sec}:{bucket}"

    async def hit(self, *, identity: str, window_sec: int) -> int | None:
        """Register a request for ``identity``; return the window count or ``None``.

        ``None`` means the backend is disabled/unreachable (fail-open signal).
        """
        window = max(1, int(window_sec))
        key = self._bucket_key(identity, window)
        try:
            result = await self._redis.eval(script=_HIT_SCRIPT, keys=[key], args=[window])
        except RedisUnavailableError:
            # Explicit fail-open policy (see module docstring): never hard-block
            # billing traffic on a cache outage.
            logger.warning("billing rate limiter redis outage; failing open")
            return None
        if result is None:
            return None
        try:
            return int(result)
        except (TypeError, ValueError):
            return None
