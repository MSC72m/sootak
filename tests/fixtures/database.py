"""Database fixtures for tests.

This module provides fixtures for database setup, migrations,
and transaction management in tests.
"""

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


@pytest_asyncio.fixture
async def clean_database(db_session: AsyncSession):
    """Clean database before and after test.
    
    This fixture ensures the database is clean before each test
    and cleans up after the test completes.
    """
    # Clean before test
    await _clean_all_tables(db_session)
    
    yield
    
    # Clean after test (transaction rollback handles this)
    pass


async def _clean_all_tables(session: AsyncSession):
    """Clean all tables in the database.
    
    This function truncates all tables to ensure a clean state.
    Note: In practice, transaction rollback is preferred for performance.
    """
    # Get all table names
    result = await session.execute(
        text("""
            SELECT tablename FROM pg_tables 
            WHERE schemaname = 'public'
            AND tablename NOT LIKE 'alembic%'
        """)
    )
    tables = [row[0] for row in result.fetchall()]
    
    # Truncate all tables
    if tables:
        await session.execute(
            text(f"TRUNCATE TABLE {', '.join(tables)} CASCADE")
        )
        await session.commit()


@pytest.fixture
def db_transaction_rollback():
    """Marker fixture for tests that need transaction rollback.
    
    Tests using this fixture will have their database changes
    rolled back automatically.
    """
    return True

