from sootak.platform.redis.client import RedisClient


class LockRepository:
    """Redis-based distributed locking repository."""

    def __init__(self) -> None:
        self._redis = RedisClient()

    async def acquire_lock(
        self, *, key: str, owner: str, ttl_sec: int = 30
    ) -> bool:
        """Acquire lock if available."""
        return bool(await self._redis.set(key=key, value=owner, ex=ttl_sec, nx=True))

    async def release_lock(self, *, key: str, owner: str) -> bool:
        """Release lock if owned by this owner."""
        script = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
else
    return 0
end
"""
        result = await self._redis.eval(script=script, keys=[key], args=[owner])
        return bool(result)

    async def renew_lock(self, *, key: str, owner: str, ttl_sec: int) -> bool:
        """Renew lock if owned."""
        script = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('EXPIRE', KEYS[1], ARGV[2])
else
    return 0
end
"""
        result = await self._redis.eval(script=script, keys=[key], args=[ttl_sec])
        return bool(result)
