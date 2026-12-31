"""Alembic environment for the **billing module's own** migration namespace.

This env is intentionally self-contained and depends on NO app internals: it
targets :data:`BillingBase.metadata` (the module-local declarative metadata) and
reads its database URL from the Alembic config (``sqlalchemy.url``) or, if unset,
from the ``BILLING_DATABASE_URL`` environment variable.

It is **not** part of the host application's ``alembic/`` history (which keeps
owning the production billing tables). It exists so the module can carry and
apply its own schema when dropped into another project — see
``docs/billing/reuse-guide.md`` and the sibling ``README.md``.
"""

from __future__ import annotations

import asyncio
from logging.config import fileConfig
import os

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

# Importing the models registers every billing table on ``BillingBase.metadata``.
from sootak.modules.billing.infrastructure import models as _billing_models  # noqa: F401
from sootak.modules.billing.infrastructure.base import BillingBase


config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Resolve the DB URL: explicit config wins, else the env var.
_url = config.get_main_option("sqlalchemy.url") or os.getenv("BILLING_DATABASE_URL")
if _url:
    config.set_main_option("sqlalchemy.url", _url)

target_metadata = BillingBase.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        compare_type=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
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
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
