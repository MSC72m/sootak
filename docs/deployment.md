# Deployment Guide

This document provides comprehensive instructions for deploying the Sootak transcription service with Bale mini app integration. It covers prerequisites, environment setup, deployment procedures, health verification, and troubleshooting.

## Table of Contents

1. [Prerequisites](#prerequisites)
2. [Environment Variables](#environment-variables)
3. [Deployment Environments](#deployment-environments)
4. [Frontend Deployment](#frontend-deployment)
5. [Backend Deployment](#backend-deployment)
6. [Database Migrations](#database-migrations)
7. [Health Check Verification](#health-check-verification)
8. [Rollback Procedures](#rollback-procedures)
9. [Troubleshooting](#troubleshooting)
10. [Deployment Checklist](#deployment-checklist)

## Prerequisites

Before deploying the Sootak service, ensure you have the following prerequisites installed and configured:

### Required Tools

- **Docker**: Version 20.10 or later
  - Installation: https://docs.docker.com/get-docker/
  - Verify: `docker --version`

- **Docker Compose**: Version 2.0 or later
  - Installation: https://docs.docker.com/compose/install/
  - Verify: `docker-compose --version`

- **SSH Access**: For remote server deployment
  - SSH key configured for target server
  - SSH client installed on local machine

- **Git**: For cloning and managing the repository
  - Installation: https://git-scm.com/downloads
  - Verify: `git --version`

- **GitHub CLI (gh)**: For managing deployments and releases
  - Installation: https://cli.github.com/
  - Verify: `gh --version`

- **curl**: For health checks and API verification
  - Usually pre-installed on macOS and Linux
  - Verify: `curl --version`

- **Node.js and npm**: For frontend deployment (if building frontend)
  - Node.js 18+: https://nodejs.org/
  - Verify: `node --version && npm --version`

### System Requirements

- **CPU**: Minimum 2 cores (4+ cores recommended for production)
- **Memory**: Minimum 4GB RAM (8GB+ recommended for production)
- **Disk Space**: Minimum 20GB free space (50GB+ recommended for production)
- **Network**: Stable internet connection for pulling Docker images

### Access Requirements

- Docker Hub or GitHub Container Registry access (for pulling images)
- SSH access to deployment server
- Database access credentials
- API keys for external services (OpenAI, Bale, Zarinpal)

## Environment Variables

The deployment requires several environment variables to be configured. These can be set in a `.env` file or passed directly to Docker Compose.

### Core Configuration

```bash
# Application environment
APP_ENV=production              # dev, staging, or production
APP_DEBUG=false                 # Enable debug mode (false for production)
API_V1_PREFIX=/v1              # API version prefix

# Database configuration
POSTGRES_DSN=postgresql+asyncpg://user:password@host:5432/sootak
POSTGRES_USER=postgres
POSTGRES_PASSWORD=<generate-a-strong-random-password>
POSTGRES_DB=sootak

# Message queue configuration
RABBITMQ_URL=amqp://user:password@host:5672/
RABBITMQ_DEFAULT_USER=admin
RABBITMQ_DEFAULT_PASS=<generate-a-strong-random-password>

# Redis configuration
REDIS_ENABLED=true
REDIS_HOST=redis
REDIS_PORT=6379
REDIS_DB=0
REDIS_PASSWORD=                # Leave empty if no password

# Queue names
QUEUE_NAME_PREPARE=q.transcription.prepare
QUEUE_NAME_CHUNK=q.transcription.chunk
QUEUE_NAME_ADAPTER_BALE_ORCHESTRATE=q.adapter.bale.orchestrate
QUEUE_NAME_ADAPTER_BALE_DELIVERY=q.adapter.bale.delivery
QUEUE_NAME_ADAPTER_BALE_MEDIA_INGEST=q.adapter.bale.media.ingest
```

### Storage Configuration

```bash
# S3/MinIO configuration
S3_BUCKET_NAME=voice-messages
S3_REGION=us-east-1
S3_ACCESS_KEY_ID=minioadmin
S3_SECRET_ACCESS_KEY=<generate-a-strong-random-password>
S3_ENDPOINT_URL=http://minio:9000
S3_ADDRESSING_STYLE=path
S3_BOOTSTRAP_BUCKET_ON_STARTUP=true
```

### Audio Processing Configuration

```bash
# Audio chunking
CHUNK_MIN_SEC=15
CHUNK_TARGET_SEC=25
CHUNK_MAX_SEC=40
CHUNK_SEARCH_RADIUS_SEC=6
ASR_SILERO_VAD_MODEL_PATH=models/silero-vad.onnx
ASR_SILERO_VAD_THRESHOLD=0.50
ASR_SILERO_VAD_EXIT_THRESHOLD=0.35
ASR_SILERO_VAD_MIN_SPEECH_SEC=0.25
ASR_SILERO_VAD_MIN_SILENCE_SEC=0.25
ASR_SILERO_VAD_SPEECH_PAD_SEC=0.15
ASR_SILERO_VAD_MERGE_GAP_SEC=0.30
ASR_FORCED_SPLIT_OVERLAP_SEC=0.75

# Retention policies
RETENTION_RAW_AUDIO_DAYS=7
RETENTION_CHUNKS_DAYS=3
RETENTION_OUTPUTS_DAYS=30
```

### ASR Configuration

```bash
# OpenAI Whisper API
ASR_API_BASE_URL=https://api.openai.com/v1
ASR_API_KEY=sk-...                    # Your OpenAI API key
ASR_MODEL=whisper-1
ASR_TIMEOUT_SEC=120

# Rate limiting
ASR_RATE_LIMIT_ENABLED=true
ASR_RATE_LIMIT_REFRESH_SEC=3
ASR_DEFAULT_REQUESTS_PER_MINUTE=500
ASR_DEFAULT_TOKENS_PER_MINUTE=500000
ASR_DEFAULT_BURST_REQUESTS=20
ASR_RATE_LIMIT_SAFETY_FACTOR=1.0
ASR_ESTIMATED_TOKENS_PER_MB=25000
ASR_MIN_TOKENS_PER_REQUEST=200
ASR_GLOBAL_RATE_LIMIT_ENABLED=true
```

### Bale Integration Configuration

```bash
# Bale bot configuration
BALE_BOT_TOKEN=your_bot_token_here
BALE_API_BASE_URL=https://tapi.bale.ai
BALE_API_FILE_BASE_URL=https://tapi.bale.ai
BALE_BACKEND_API_BASE_URL=http://app:8000
BALE_BACKEND_API_TIMEOUT_SEC=30
BALE_INGRESS_POLL_TIMEOUT_SEC=30
BALE_INGRESS_UPDATE_BATCH_LIMIT=100
BALE_ORCHESTRATE_POLL_INTERVAL_SEC=2.5
BALE_STATUS_MIN_EDIT_INTERVAL_SEC=0.75
BALE_MINIAPP_URL=http://app:8000/miniapp
```

### Metrics Configuration

```bash
# Metrics collection
METRICS_DB_ENABLED=true
METRICS_FLUSH_INTERVAL_SEC=10
METRICS_QUEUE_MAXSIZE=10000
```

### Worker Configuration

```bash
# Worker processes
WORKER_PROCESSES=4
WORKER_MAX_ASYNC_TASKS=25
WORKER_MAX_PREFETCH=100
WORKER_PREPARE_IO_FANOUT=20
```

### Docker Image Configuration

```bash
# Docker image
SOOTAK_IMAGE=ghcr.io/msc72m/sootak:latest
RABBITMQ_IMAGE=rabbitmq:3-management
PYTHON_IMAGE=python:3.13-slim-bookworm

# Mirror configuration (for restricted networks)
USE_MIRROR=false
APT_MIRROR=https://repo.ito.gov.ir/repo/package/Debian/Bookworm-12/
APT_SECURITY_MIRROR=https://repo.ito.gov.ir/repo/package/Debian-security/Bookworm-12/updates/
PYPI_MIRROR=https://package-mirror.liara.ir/repository/pypi/
PYPI_EXTRA_MIRROR=https://pypi.org/simple
```

## Deployment Environments

The Sootak service supports three deployment environments:

### Development (dev)

- **Purpose**: Local development and testing
- **Configuration**: Relaxed security, debug enabled
- **Database**: Local PostgreSQL
- **API Base URL**: `http://localhost:8000`
- **Deployment**: `./scripts/deploy_backend.sh dev latest`

### Staging

- **Purpose**: Pre-production testing and validation
- **Configuration**: Production-like setup with test data
- **Database**: Staging PostgreSQL
- **API Base URL**: `https://staging-api.example.com`
- **Deployment**: `./scripts/deploy_backend.sh staging v1.0.0`

### Production

- **Purpose**: Live service for end users
- **Configuration**: Strict security, monitoring enabled
- **Database**: Production PostgreSQL with backups
- **API Base URL**: `https://api.example.com`
- **Deployment**: `./scripts/deploy_backend.sh production v1.0.0`

## Frontend Deployment

The frontend deployment process builds the mini app and uploads assets to the backend.

### Prerequisites

- Node.js 18+ installed
- npm or yarn package manager
- Frontend source code in `frontend/` directory
- Build script configured in `package.json`

### Deployment Steps

1. **Build Frontend**

   ```bash
   cd frontend
   npm ci                    # Install dependencies
   npm run lint             # Run linting
   npm run type-check       # Run type checking
   npm run build            # Build for production
   ```

2. **Configure API Base URL**

   The deployment script automatically configures the API base URL for the target environment:

   ```bash
   # Development
   ./scripts/deploy_frontend.sh dev http://localhost:8000

   # Staging
   ./scripts/deploy_frontend.sh staging https://staging-api.example.com

   # Production
   ./scripts/deploy_frontend.sh production https://api.example.com
   ```

3. **Upload Assets**

   The script copies built assets to the backend's static directory:

   ```
   frontend/dist/* → src/sootak/app/static/
   ```

4. **Cache Busting**

   Assets are renamed with MD5 hashes for cache busting:

   ```
   app.js → app.a1b2c3d4.js
   style.css → style.e5f6g7h8.css
   ```

### Automated Frontend Deployment

```bash
# Deploy frontend to production
./scripts/deploy_frontend.sh production https://api.example.com

# The script will:
# 1. Validate environment
# 2. Check prerequisites (Node.js, npm, curl)
# 3. Build frontend for production
# 4. Configure API base URL
# 5. Upload assets to backend
# 6. Verify deployment
# 7. Generate deployment report
```

### Frontend Deployment Report

After deployment, a report is generated at:

```
deployment_report_frontend_YYYYMMDD_HHMMSS.txt
```

The report includes:
- Deployment status (SUCCESS/FAILED)
- Timestamp and environment
- Number of assets deployed
- API base URL configuration
- Any errors encountered

## Backend Deployment

The backend deployment process pulls the latest Docker image, runs migrations, and restarts containers.

### Prerequisites

- Docker and Docker Compose installed
- SSH access to deployment server
- Docker image available in registry
- Database credentials configured

### Deployment Steps

1. **Prepare Environment**

   Create or update `.env` file with required variables:

   ```bash
   cp .env.example .env
   # Edit .env with production values
   ```

2. **Backup Current State**

   The deployment script automatically backs up the current state:

   ```
   .deployment_backups/backup_YYYYMMDD_HHMMSS/
   ├── previous_image.txt
   ├── .env.backup
   └── docker_state.txt
   ```

3. **Pull Latest Image**

   ```bash
   docker pull ghcr.io/msc72m/sootak:latest
   ```

4. **Run Database Migrations**

   ```bash
   docker-compose -f docker-compose.deploy.yml exec app alembic upgrade heads
   ```

5. **Restart Containers**

   ```bash
   docker-compose -f docker-compose.deploy.yml down
   docker-compose -f docker-compose.deploy.yml up -d
   ```

### Automated Backend Deployment

```bash
# Deploy backend to production
./scripts/deploy_backend.sh production latest

# The script will:
# 1. Validate environment
# 2. Check prerequisites (Docker, Docker Compose, curl)
# 3. Backup current deployment state
# 4. Pull latest Docker image
# 5. Restart Docker containers
# 6. Run database migrations
# 7. Verify container status
# 8. Verify health checks
# 9. Generate deployment report
```

### Backend Deployment Report

After deployment, a report is generated at:

```
deployment_report_backend_YYYYMMDD_HHMMSS.txt
```

The report includes:
- Deployment status (SUCCESS/FAILED)
- Timestamp and environment
- Image tag deployed
- Container status
- Any errors encountered

## Database Migrations

Database migrations are managed using Alembic and run automatically during deployment.

### Migration Files

Migration files are located in `alembic/versions/`:

```
alembic/versions/
├── 0001_initial_schema.py
├── 0002_add_uploading_status.py
├── 0003_add_upload_sessions_and_progress.py
└── ...
```

### Running Migrations

**Automatic (during deployment)**:

```bash
./scripts/deploy_backend.sh production latest
```

**Manual**:

```bash
# Upgrade to latest version
docker-compose -f docker-compose.deploy.yml exec app alembic upgrade heads

# Upgrade to specific version
docker-compose -f docker-compose.deploy.yml exec app alembic upgrade 0010

# Downgrade to previous version
docker-compose -f docker-compose.deploy.yml exec app alembic downgrade -1

# Show current version
docker-compose -f docker-compose.deploy.yml exec app alembic current

# Show migration history
docker-compose -f docker-compose.deploy.yml exec app alembic history
```

### Creating New Migrations

```bash
# Create a new migration
docker-compose -f docker-compose.deploy.yml exec app alembic revision --autogenerate -m "Description of changes"

# Review the generated migration file
# Edit if necessary
# Test locally before deploying
```

## Health Check Verification

After deployment, verify that all services are healthy.

### API Health Check

```bash
# Check API health
curl http://localhost:8000/health

# Expected response:
# {"status": "ok"}
```

### Database Health Check

```bash
# Check database connectivity
curl http://localhost:8000/v1/miniapp/plans

# Expected response:
# List of available plans
```

### Container Status

```bash
# Check all containers
docker-compose -f docker-compose.deploy.yml ps

# Expected output:
# NAME                COMMAND                  SERVICE             STATUS
# sootak-app-1        "uvicorn sootak.app..."  app                 Up 2 minutes
# sootak-worker-1     "taskiq worker..."       worker              Up 2 minutes
# sootak-postgres-1   "postgres"               postgres            Up 2 minutes
# sootak-rabbitmq-1   "rabbitmq-server"        rabbitmq            Up 2 minutes
# sootak-redis-1      "redis-server"           redis               Up 2 minutes
```

### Service Logs

```bash
# View logs for all services
docker-compose -f docker-compose.deploy.yml logs -f

# View logs for specific service
docker-compose -f docker-compose.deploy.yml logs -f app

# View logs for last 100 lines
docker-compose -f docker-compose.deploy.yml logs --tail=100 app
```

### Performance Metrics

```bash
# Check container resource usage
docker stats

# Check database connections
docker-compose -f docker-compose.deploy.yml exec postgres psql -U postgres -c "SELECT count(*) FROM pg_stat_activity;"

# Check RabbitMQ queue status
# Access RabbitMQ management UI at http://localhost:15672
# Default credentials: admin/admin
```

## Rollback Procedures

If deployment fails or issues are detected, follow these rollback procedures.

### Automatic Rollback

The deployment scripts include automatic rollback on failure:

```bash
# If deployment fails, the script will:
# 1. Stop current containers
# 2. Restore previous Docker image
# 3. Restart containers with previous configuration
# 4. Verify health checks
```

### Manual Rollback

If automatic rollback fails or you need to manually rollback:

1. **Stop Current Containers**

   ```bash
   docker-compose -f docker-compose.deploy.yml down
   ```

2. **Restore Previous Configuration**

   ```bash
   # Restore .env file
   cp .deployment_backups/backup_YYYYMMDD_HHMMSS/.env.backup .env

   # Restore previous image (if needed)
   PREVIOUS_IMAGE=$(cat .deployment_backups/backup_YYYYMMDD_HHMMSS/previous_image.txt)
   docker tag $PREVIOUS_IMAGE ghcr.io/msc72m/sootak:previous
   ```

3. **Restart Containers**

   ```bash
   docker-compose -f docker-compose.deploy.yml up -d
   ```

4. **Verify Health**

   ```bash
   curl http://localhost:8000/health
   ```

### Database Rollback

If database migrations fail:

```bash
# Downgrade to previous migration
docker-compose -f docker-compose.deploy.yml exec app alembic downgrade -1

# Verify database state
docker-compose -f docker-compose.deploy.yml exec postgres psql -U postgres -d sootak -c "\dt"
```

### Frontend Rollback

If frontend deployment fails:

```bash
# Restore previous static files
cp -r src/sootak/app/static.backup/* src/sootak/app/static/

# Restart app container
docker-compose -f docker-compose.deploy.yml restart app
```

## Troubleshooting

### Common Issues and Solutions

#### Docker Image Pull Fails

**Problem**: `docker pull` fails with authentication error

**Solution**:
```bash
# Login to Docker registry
docker login ghcr.io

# Or use GitHub token
echo $GITHUB_TOKEN | docker login ghcr.io -u USERNAME --password-stdin

# Retry deployment
./scripts/deploy_backend.sh production latest
```

#### Database Connection Fails

**Problem**: `POSTGRES_DSN` connection error

**Solution**:
```bash
# Verify database is running
docker-compose -f docker-compose.deploy.yml ps postgres

# Check database logs
docker-compose -f docker-compose.deploy.yml logs postgres

# Verify connection string
echo $POSTGRES_DSN

# Test connection manually
docker-compose -f docker-compose.deploy.yml exec postgres psql -U postgres -c "SELECT 1"
```

#### Migrations Fail

**Problem**: `alembic upgrade heads` fails

**Solution**:
```bash
# Check current migration version
docker-compose -f docker-compose.deploy.yml exec app alembic current

# Check migration history
docker-compose -f docker-compose.deploy.yml exec app alembic history

# Downgrade to previous version
docker-compose -f docker-compose.deploy.yml exec app alembic downgrade -1

# Check database state
docker-compose -f docker-compose.deploy.yml exec postgres psql -U postgres -d sootak -c "\dt"
```

#### Health Checks Fail

**Problem**: Health check endpoint returns error

**Solution**:
```bash
# Check API logs
docker-compose -f docker-compose.deploy.yml logs app

# Check if app is running
docker-compose -f docker-compose.deploy.yml ps app

# Restart app container
docker-compose -f docker-compose.deploy.yml restart app

# Wait for app to start
sleep 10

# Retry health check
curl http://localhost:8000/health
```

#### Out of Disk Space

**Problem**: Docker build or deployment fails due to disk space

**Solution**:
```bash
# Check disk usage
df -h

# Clean up Docker images
docker image prune -a

# Clean up Docker volumes
docker volume prune

# Clean up Docker containers
docker container prune

# Check Docker disk usage
docker system df
```

#### Memory Issues

**Problem**: Containers crash due to out of memory

**Solution**:
```bash
# Check container memory usage
docker stats

# Increase memory limit in docker-compose.deploy.yml
# Add to service:
#   deploy:
#     resources:
#       limits:
#         memory: 2G

# Restart containers
docker-compose -f docker-compose.deploy.yml restart
```

#### Network Issues

**Problem**: Containers cannot communicate with each other

**Solution**:
```bash
# Check Docker network
docker network ls

# Inspect network
docker network inspect sootak_default

# Verify DNS resolution
docker-compose -f docker-compose.deploy.yml exec app ping postgres

# Check firewall rules
sudo iptables -L -n
```

### Debug Mode

Enable debug mode for more detailed logging:

```bash
# Set debug environment variable
export APP_DEBUG=true

# Restart containers
docker-compose -f docker-compose.deploy.yml restart app

# View debug logs
docker-compose -f docker-compose.deploy.yml logs -f app
```

### Getting Help

If you encounter issues not covered here:

1. Check deployment report: `deployment_report_*.txt`
2. Review container logs: `docker-compose logs -f`
3. Check GitHub issues: https://github.com/msc72m/sootak/issues
4. Contact support with deployment report and logs

## Deployment Checklist

Use this checklist before deploying to production:

### Pre-Deployment

- [ ] All tests passing locally
- [ ] Code reviewed and merged to main branch
- [ ] Docker image built and pushed to registry
- [ ] Environment variables configured
- [ ] Database backups created
- [ ] Deployment scripts reviewed
- [ ] Team notified of deployment window
- [ ] Rollback plan documented

### Deployment

- [ ] Run frontend deployment: `./scripts/deploy_frontend.sh production https://api.example.com`
- [ ] Verify frontend assets deployed
- [ ] Run backend deployment: `./scripts/deploy_backend.sh production latest`
- [ ] Verify all containers running
- [ ] Verify health checks passing
- [ ] Verify database migrations completed
- [ ] Check deployment reports for errors

### Post-Deployment

- [ ] Verify API endpoints responding
- [ ] Check application logs for errors
- [ ] Verify database connectivity
- [ ] Test critical user journeys
- [ ] Monitor error rates and performance
- [ ] Verify monitoring and alerting
- [ ] Document deployment in changelog
- [ ] Notify team of successful deployment

### Monitoring

- [ ] Set up alerts for health check failures
- [ ] Monitor error rates
- [ ] Monitor response times
- [ ] Monitor resource usage (CPU, memory, disk)
- [ ] Monitor database connections
- [ ] Monitor queue depths
- [ ] Set up log aggregation
- [ ] Set up performance monitoring

### Rollback Readiness

- [ ] Backup created and verified
- [ ] Previous version tagged and available
- [ ] Rollback procedure tested
- [ ] Team trained on rollback process
- [ ] Communication plan for rollback
- [ ] Estimated rollback time documented

---

For more information, see:
- [README.md](../README.md) - Project overview
- [docs/api-contracts-v1.md](./api-contracts-v1.md) - API documentation
- [docs/data-model-v1.md](./data-model-v1.md) - Data model documentation
