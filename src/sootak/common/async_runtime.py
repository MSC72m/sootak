from abc import ABC, abstractmethod
import asyncio
from collections.abc import Awaitable, Iterable
from contextlib import asynccontextmanager
from typing import TypeVar


T = TypeVar("T")


async def gather_with_fanout_limit(
    coroutines: Iterable[Awaitable[T]],
    *,
    max_concurrency: int,
) -> list[T]:
    pending = list(coroutines)
    if not pending:
        return []

    semaphore = asyncio.Semaphore(max(1, max_concurrency))

    async def run(coroutine: Awaitable[T]) -> T:
        async with semaphore:
            return await coroutine

    tasks = [asyncio.create_task(run(coroutine)) for coroutine in pending]
    return await asyncio.gather(*tasks)


class BaseLimiter(ABC):
    @asynccontextmanager
    async def permit(self, **kwargs):
        await self.acquire(**kwargs)
        try:
            yield
        finally:
            await self.release(**kwargs)

    @abstractmethod
    async def acquire(self, **kwargs) -> None:
        raise NotImplementedError

    async def release(self, **kwargs) -> None:
        del kwargs


class SemaphoreLimiter(BaseLimiter):
    def __init__(self, *, max_inflight: int) -> None:
        self._semaphore = asyncio.Semaphore(max(1, max_inflight))

    async def acquire(self, **kwargs) -> None:
        del kwargs
        await self._semaphore.acquire()

    async def release(self, **kwargs) -> None:
        del kwargs
        self._semaphore.release()
