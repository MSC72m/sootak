from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from sootak.common.config import get_settings
from sootak.modules.billing.infrastructure import (
    models as _billing_models,  # noqa: F401 - registers metadata
)
from sootak.modules.billing.infrastructure.base import BillingBase
from sootak.modules.intelligence.infrastructure import (
    models as _intelligence_models,  # noqa: F401 - registers metadata
)
from sootak.modules.transcription.infrastructure import (
    models as _models,  # noqa: F401 - registers metadata
)
from sootak.platform.db.base import Base


config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

settings = get_settings()
config.set_main_option("sqlalchemy.url", settings.postgres_dsn)

# Billing now owns a dedicated metadata (``BillingBase.metadata``) so its schema
# is decoupled from the app-wide ``Base``. Autogenerate still needs to see both,
# so the target is the list of metadatas. Note ``upgrade``/``downgrade`` do not
# use ``target_metadata`` at all — running the existing hand-written migrations
# (``alembic upgrade heads``) is entirely unaffected by this change.
target_metadata = [Base.metadata, BillingBase.metadata]


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        compare_type=True,
        compare_server_default=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        compare_server_default=True,
    )

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    import asyncio

    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
