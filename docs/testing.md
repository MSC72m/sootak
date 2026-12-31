# Testing Documentation

This document describes how to run tests locally, set up the test environment, and use test data factories.

## Table of Contents

- [Quick Start](#quick-start)
- [Test Environment Setup](#test-environment-setup)
- [Running Tests](#running-tests)
- [Test Data Factories](#test-data-factories)
- [Test Markers and Categories](#test-markers-and-categories)
- [Debugging Tests](#debugging-tests)
- [Test Coverage](#test-coverage)

## Quick Start

### Prerequisites

- Python 3.13+ (via `uv`)
- Docker (required): integration/e2e tests spin up real
  Postgres/MinIO/RabbitMQ/Redis via testcontainers and run
  `alembic upgrade heads` — no local database setup needed.
- ffmpeg/ffprobe on PATH (audio chunking tests)

### Setup

1. Install dependencies:
```bash
uv sync --extra dev
```

2. No test database setup: the Docker harness
   (`tests/fixtures/docker_harness.py`) creates ephemeral, migrated
   Postgres/MinIO/RabbitMQ/Redis per session.

### Test layers

| Layer | What | Where |
| --- | --- | --- |
| Unit | domain/services with fakes at un-owned boundaries only | `tests/{billing,transcription,asr,clients,security,app}` |
| Bot contract | real aiogram dispatcher vs fake Bot-API HTTP server + fake backend API, parametrized Bale/Telegram | `tests/clients/test_platform_parity.py`, `test_bale_*`, `test_telegram_*` |
| Integration | real migrated Postgres (+ MinIO/RabbitMQ/Redis), real repos/workers, fake ASR/storage transport | `tests/integration/**` |
| Long-audio e2e | ~6 min real speech → real ffmpeg/Silero chunking → out-of-order chunk merge, retry, exactly-once settle | `tests/integration/test_long_transcription_e2e.py` |
| E2E journeys | auth → purchase → credit-once, reserve/settle/release over HTTP | `tests/e2e/` |
| Frontend | Vitest + Testing Library (apiClient contract, platform detection, view error states) | `src/sootak/modules/miniapp/frontend/src/**/__tests__` |
| Full-stack smoke | Compose stack + fake ASR + real pipeline | `./scripts/smoke.sh` |
| Live (opt-in) | real bot tokens / AI provider | `scripts/smoke_live_bots.py`, `pytest -m live` (needs `SOOTAK_LIVE_AI_TESTS=1`) |

Journey × platform coverage is inventoried in `docs/test-matrix.md`.

3. Run tests:
```bash
# Run all tests
pytest

# Run specific test file
pytest tests/integration/auth/test_auth_service.py

# Run specific test class
pytest tests/integration/auth/test_auth_service.py::TestJWTTokenGeneration

# Run specific test
pytest tests/integration/auth/test_auth_service.py::TestJWTTokenGeneration::test_jwt_token_generation_with_valid_credentials
```

## Test Environment Setup

### Database Configuration

The test environment uses a separate PostgreSQL database for testing. Configure it with environment variables:

```bash
# Test database URL (default: postgresql+asyncpg://postgres:postgres@localhost:5432/sootak_test)
export TEST_DATABASE_URL="postgresql+asyncpg://user:password@host:5432/sootak_test"
```

### Docker Compose Setup

Use the provided `docker-compose.yml` to run test dependencies:

```bash
# Start all services
docker-compose up -d

# Stop all services
docker-compose down

# View logs
docker-compose logs -f postgres
```

### Test Database Initialization

The test database is automatically initialized when tests run:

1. Tables are created from SQLAlchemy models
2. Migrations are applied (if using Alembic)
3. Test data is seeded using factories
4. Database is cleaned up after tests complete

## Running Tests

### Run All Tests

```bash
# Run all tests
pytest

# Run with verbose output
pytest -v

# Run with coverage report
pytest --cov=src/sootak --cov-report=html
```

### Run Tests by Category

```bash
# Run only unit tests
pytest -m unit

# Run only integration tests
pytest -m integration

# Run only end-to-end tests
pytest -m e2e

# Run only security tests
pytest -m security

# Run tests excluding slow tests
pytest -m "not slow"
```

### Run Tests by Module

```bash
# Run auth module tests
pytest tests/integration/auth/

# Run billing module tests
pytest tests/integration/billing/

# Run API endpoint tests
pytest tests/integration/api/

# Run security tests
pytest tests/security/
```

### Run Tests in Parallel

```bash
# Run tests in parallel (requires pytest-xdist)
pytest -n auto

# Run with specific number of workers
pytest -n 4
```

### Run Tests with Specific Options

```bash
# Stop on first failure
pytest -x

# Show print statements
pytest -s

# Show slowest tests
pytest --durations=10

# Run tests matching pattern
pytest -k "test_auth"

# Run tests excluding pattern
pytest -k "not slow"
```

## Test Data Factories

Test data factories provide reusable functions for creating test data. They are located in `tests/factories/`.

### Auth Factories

Located in `tests/factories/auth_factories.py`:

```python
from tests.factories.auth_factories import (
    create_valid_bale_init_data,
    create_invalid_bale_init_data,
    create_expired_bale_init_data,
    create_test_user,
    create_test_auth_token,
)

# Create valid InitData with correct HMAC signature
init_data = create_valid_bale_init_data(user_id="12345")

# Create invalid InitData with wrong signature
invalid_init_data = create_invalid_bale_init_data()

# Create expired InitData
expired_init_data = create_expired_bale_init_data()

# Create test user
user = create_test_user(user_id="bale:12345")

# Create test auth token
token = create_test_auth_token(user_id="bale:12345")
```

### Billing Factories

Located in `tests/factories/billing_factories.py`:

```python
from tests.factories.billing_factories import (
    create_test_plan,
    create_test_subscription,
    create_test_transaction,
    create_test_credit_balance,
    create_test_usage_event,
)

# Create test plan
plan = create_test_plan(name="Basic", price=10000)

# Create test subscription
subscription = create_test_subscription(user_id="bale:12345", plan_id=1)

# Create test transaction
transaction = create_test_transaction(
    user_id="bale:12345",
    amount=10000,
    status="completed"
)

# Create test credit balance
balance = create_test_credit_balance(user_id="bale:12345", amount=50000)

# Create test usage event
event = create_test_usage_event(user_id="bale:12345", cost=1000)
```

### Using Factories in Tests

```python
import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from tests.factories.auth_factories import create_valid_bale_init_data
from tests.factories.billing_factories import create_test_plan

@pytest.mark.integration
async def test_user_purchase_plan(db_session: AsyncSession):
    # Create test data using factories
    init_data = create_valid_bale_init_data(user_id="12345")
    plan = await create_test_plan(db_session, name="Premium", price=50000)
    
    # Use test data in test
    result = await auth_service.exchange_credentials_for_token(
        credentials=init_data,
        session=db_session,
    )
    
    assert result.success is True
```

## Test Markers and Categories

Tests are organized using pytest markers for easy filtering:

### Available Markers

- `@pytest.mark.unit` - Unit tests (fast, isolated)
- `@pytest.mark.integration` - Integration tests (use real database)
- `@pytest.mark.e2e` - End-to-end tests (complete user journeys)
- `@pytest.mark.security` - Security tests (verify best practices)
- `@pytest.mark.slow` - Slow running tests

### Using Markers

```bash
# Run only unit tests
pytest -m unit

# Run integration and e2e tests
pytest -m "integration or e2e"

# Run all tests except slow tests
pytest -m "not slow"

# Run security tests
pytest -m security
```

### Adding Markers to Tests

```python
import pytest

@pytest.mark.unit
def test_something():
    pass

@pytest.mark.integration
async def test_something_with_database(db_session):
    pass

@pytest.mark.e2e
async def test_complete_user_journey(db_session):
    pass

@pytest.mark.security
def test_security_feature():
    pass

@pytest.mark.slow
def test_slow_operation():
    pass
```

## Debugging Tests

### Print Debugging

Use `-s` flag to show print statements:

```bash
pytest -s tests/integration/auth/test_auth_service.py
```

### Verbose Output

Use `-v` flag for verbose output:

```bash
pytest -v tests/integration/auth/test_auth_service.py
```

### Show Local Variables on Failure

Use `--tb=long` for detailed traceback:

```bash
pytest --tb=long tests/integration/auth/test_auth_service.py
```

### Debug with pdb

Add breakpoint in test:

```python
def test_something():
    result = some_function()
    breakpoint()  # Execution will pause here
    assert result is True
```

Run with `-s` flag:

```bash
pytest -s tests/integration/auth/test_auth_service.py
```

### Debug Async Tests

For async tests, use `pytest-asyncio` debugging:

```python
@pytest.mark.asyncio
async def test_something_async():
    result = await some_async_function()
    breakpoint()  # Execution will pause here
    assert result is True
```

### View Test Logs

Tests log to stdout. Use `-s` flag to see logs:

```bash
pytest -s --log-cli-level=DEBUG tests/integration/auth/test_auth_service.py
```

### Run Single Test with Full Output

```bash
pytest -vvs tests/integration/auth/test_auth_service.py::TestJWTTokenGeneration::test_jwt_token_generation_with_valid_credentials
```

## Test Coverage

### Generate Coverage Report

```bash
# Generate coverage report
pytest --cov=src/sootak --cov-report=html

# View HTML report
open htmlcov/index.html
```

### Coverage Thresholds

The project enforces minimum coverage thresholds:

- Auth module: 80%
- Billing module: 80%
- API endpoints: 70%
- Overall: 60%

### Check Coverage by Module

```bash
# Show coverage by module
pytest --cov=src/sootak --cov-report=term-missing

# Show coverage for specific module
pytest --cov=src/sootak/modules/auth --cov-report=term-missing
```

### Exclude Files from Coverage

Coverage configuration in `pyproject.toml`:

```toml
[tool.coverage.run]
omit = [
    "*/tests/*",
    "*/migrations/*",
    "*/__pycache__/*",
]

[tool.coverage.report]
exclude_lines = [
    "pragma: no cover",
    "def __repr__",
    "raise AssertionError",
    "raise NotImplementedError",
    "if __name__ == .__main__.:",
]
```

## Best Practices

### Test Organization

- Keep tests close to source code
- Use descriptive test names
- Group related tests in classes
- Use fixtures for common setup

### Test Data

- Use factories for test data creation
- Keep test data minimal and focused
- Clean up test data after tests
- Use real database for integration tests

### Assertions

- Use clear, specific assertions
- Include assertion messages
- Test one thing per test
- Test both success and failure cases

### Performance

- Use database transactions for isolation
- Mock external services
- Run tests in parallel
- Optimize slow tests

### Security

- Never commit secrets in tests
- Use test-specific credentials
- Verify security best practices
- Test error handling

## Troubleshooting

### Database Connection Issues

If tests fail with database connection errors:

1. Check PostgreSQL is running:
```bash
docker-compose ps
```

2. Verify TEST_DATABASE_URL is correct:
```bash
echo $TEST_DATABASE_URL
```

3. Test database connection:
```bash
psql $TEST_DATABASE_URL -c "SELECT 1"
```

### Async Test Issues

If async tests fail with event loop errors:

1. Ensure pytest-asyncio is installed:
```bash
pip list | grep pytest-asyncio
```

2. Check pytest configuration in `pyproject.toml`:
```toml
[tool.pytest.ini_options]
asyncio_mode = "auto"
```

### Import Errors

If tests fail with import errors:

1. Ensure PYTHONPATH includes src directory:
```bash
export PYTHONPATH="${PYTHONPATH}:$(pwd)/src"
```

2. Check imports in test files:
```python
from sootak.modules.auth.application.auth_service import AuthService
```

### Fixture Issues

If tests fail with fixture errors:

1. Check fixture is defined in conftest.py
2. Verify fixture scope (function, class, module, session)
3. Check fixture dependencies

## Additional Resources

- [pytest documentation](https://docs.pytest.org/)
- [pytest-asyncio documentation](https://pytest-asyncio.readthedocs.io/)
- [SQLAlchemy testing guide](https://docs.sqlalchemy.org/en/20/faq/testing.html)
- [FastAPI testing guide](https://fastapi.tiangolo.com/advanced/testing-dependencies/)
