from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError

from sootak.modules.transcription.infrastructure.models import AsrProviderLimitModel
from sootak.platform.db.session import SessionFactory


class AsrLimitRepository:
    async def get_limits(self, *, provider: str) -> AsrProviderLimitModel | None:
        try:
            async with SessionFactory() as session:
                stmt = select(AsrProviderLimitModel).where(AsrProviderLimitModel.provider == provider)
                return (await session.execute(stmt)).scalar_one_or_none()
        except SQLAlchemyError:
            return None

    async def upsert_limits(
        self,
        *,
        provider: str,
        requests_per_minute: int,
        tokens_per_minute: int,
        burst_requests: int,
        is_enabled: bool,
    ) -> None:
        try:
            async with SessionFactory() as session:
                row = await session.get(AsrProviderLimitModel, provider)
                if row is None:
                    row = AsrProviderLimitModel(
                        provider=provider,
                        requests_per_minute=requests_per_minute,
                        tokens_per_minute=tokens_per_minute,
                        burst_requests=burst_requests,
                        is_enabled=is_enabled,
                    )
                    session.add(row)
                else:
                    row.requests_per_minute = requests_per_minute
                    row.tokens_per_minute = tokens_per_minute
                    row.burst_requests = burst_requests
                    row.is_enabled = is_enabled
                await session.commit()
        except SQLAlchemyError:
            return

    async def delete_limits(self, *, provider: str) -> None:
        try:
            async with SessionFactory() as session:
                await session.execute(
                    delete(AsrProviderLimitModel).where(AsrProviderLimitModel.provider == provider)
                )
                await session.commit()
        except SQLAlchemyError:
            return
