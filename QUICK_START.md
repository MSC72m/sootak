# Quick Start Guide

## Local Development Setup

### Prerequisites
- Docker and Docker Compose
- Git
- ngrok (for testing in Bale) - [Download](https://ngrok.com/download)

### 1. Clone and Setup
```bash
git clone <repository-url>
cd sootak
cp .env.example .env
```

### 2. Configure Environment
Edit `.env` and set:
```bash
# Required
BALE_BOT_TOKEN=<your_bot_token>
ASR_API_KEY=<your_openai_api_key>

# Optional (defaults work for local dev)
BALE_MINIAPP_URL=http://localhost:8000/miniapp
```

### 3. Start Services
```bash
# Build and start all services (frontend is built into image)
docker compose up --build

# Or run in background
docker compose up -d

# View logs
docker compose logs -f app
```

### 4. Access Services

| Service | URL | Description |
|---------|-----|-------------|
| Backend API | http://localhost:8000 | FastAPI backend |
| API Docs | http://localhost:8000/docs | Swagger UI |
| Miniapp | http://localhost:8000/miniapp | Built miniapp (production-like) |
| RabbitMQ | http://localhost:15672 | Management UI (admin/admin) |
| PostgreSQL | localhost:5432 | Database (postgres/postgres) |
| Redis | localhost:6379 | Cache / rate-limit state |
| MinIO | http://localhost:9001 | S3-compatible storage console |
| Prometheus | http://localhost:9090 | Metrics (`--profile monitoring`) |
| Grafana | http://localhost:3001 | Dashboards (`--profile monitoring`) |

### 5. Test the Miniapp

#### Option A: Browser Testing (Quick)
1. Open http://localhost:8000/miniapp
2. Test basic functionality

#### Option B: Test in Bale (Recommended)

**Complete guide**: [Testing Miniapp in Bale](docs/testing-miniapp-in-bale.md)

**Quick steps**:

```bash
# 1. Start services
docker compose up -d

# 2. Expose to internet with ngrok
ngrok http 8000
# Copy the HTTPS URL (e.g., https://abc123.ngrok.io)

# 3. Configure bot in Bale
# Open @botfather in Bale
# Send: /setminiapp
# Select your bot
# Enter: https://abc123.ngrok.io/miniapp

# 4. Open bot in Bale and test!
```

## Development Workflow

### Frontend Development (with hot-reload)

If you're actively developing the frontend:

```bash
# Start with dev override for hot-reload
docker compose -f docker-compose.yml -f docker-compose.dev.yml up

# Frontend dev server: http://localhost:3000 (hot-reload)
# Backend + miniapp: http://localhost:8000/miniapp (production build)
```

Changes to frontend code will auto-reload at port 3000.

### Backend Development
```bash
# Backend runs automatically with docker compose up
# Code changes require restart

# Restart backend only
docker compose restart app

# View backend logs
docker compose logs -f app
```

### Run Tests
```bash
# All tests
docker compose exec app pytest

# Specific test category
docker compose exec app pytest -m unit
docker compose exec app pytest -m integration

# With coverage
docker compose exec app pytest --cov=src/sootak
```

### Database Migrations
```bash
# Run migrations
docker compose exec app alembic upgrade heads

# Create new migration
docker compose exec app alembic revision --autogenerate -m "description"

# Rollback
docker compose exec app alembic downgrade -1
```

## Common Tasks

### Reset Database
```bash
docker compose down -v
docker compose up -d postgres
docker compose exec app alembic upgrade heads
```

### View Logs
```bash
# All services
docker compose logs -f

# Specific service
docker compose logs -f app
docker compose logs -f worker
docker compose logs -f frontend
```

### Rebuild Services
```bash
# Rebuild all
docker compose build

# Rebuild specific service
docker compose build app

# Rebuild and restart
docker compose up -d --build
```

### Stop Services
```bash
# Stop all
docker compose down

# Stop and remove volumes
docker compose down -v
```

## Troubleshooting

### Frontend not loading
```bash
# Check if frontend was built into image
docker compose exec app ls -la /app/src/sootak/app/static/

# If empty, rebuild image
docker compose build app
docker compose up -d app

# For dev mode with hot-reload
docker compose -f docker-compose.yml -f docker-compose.dev.yml up frontend-dev
```

### Backend errors
```bash
# Check backend logs
docker compose logs app

# Check database connection
docker compose exec app python -c "from sootak.platform.db.session import engine; print(engine)"

# Run migrations
docker compose exec app alembic upgrade heads
```

### Database connection issues
```bash
# Check postgres is running
docker compose ps postgres

# Restart postgres
docker compose restart postgres

# Check connection
docker compose exec postgres psql -U postgres -d sootak -c "SELECT 1"
```

### RabbitMQ issues
```bash
# Check RabbitMQ is running
docker compose ps rabbitmq

# Access management UI
open http://localhost:15672
# Login: admin/admin

# Restart RabbitMQ
docker compose restart rabbitmq
```

## Testing in Bale

**See complete guide**: [Testing Miniapp in Bale](docs/testing-miniapp-in-bale.md)

### 1. Setup ngrok (for local testing)
```bash
# Install ngrok
brew install ngrok  # macOS
# or download from https://ngrok.com

# Start ngrok
ngrok http 8000

# Copy the HTTPS URL (e.g., https://abc123.ngrok.io)
```

### 2. Configure Bot
```bash
# Open @botfather in Bale
/setminiapp
# Enter: https://abc123.ngrok.io/miniapp

/setmenubutton
# Set button text and URL
```

### 3. Test in Bale
1. Open your bot in Bale mobile app
2. Click the menu button
3. Miniapp should load in iframe
4. Test all features

### 4. Debug in Bale

#### Android
1. Long press version in Bale settings
2. Enable "Send logs"
3. Enable "WebView debugging"
4. Connect device to computer
5. Open chrome://inspect in Chrome
6. Select your device and inspect WebView

#### Web
1. Open bot in Bale web client
2. Open browser DevTools (F12)
3. Check Console for errors
4. Check Network tab for API calls

## Production Deployment

See [DEPLOYMENT_READY_SUMMARY.md](DEPLOYMENT_READY_SUMMARY.md) for complete deployment guide.

### Quick Deploy
```bash
# Build production image
docker build -t sootak:latest .

# Or tag and push to trigger CI/CD
git tag v1.0.0
git push origin v1.0.0
```

## Additional Resources

- [Bale Miniapp Requirements](docs/bale-miniapp-requirements.md)
- [Deployment Guide](docs/deployment.md)
- [Testing Documentation](docs/testing.md)
- [API Documentation](http://localhost:8000/docs) (when running)
