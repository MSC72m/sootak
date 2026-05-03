# Testing Miniapp in Bale - Quick Reference

## TL;DR - One Command

```bash
./scripts/test_in_bale.sh
```

This will:
1. ✅ Start all Docker services
2. ✅ Verify backend and miniapp are running
3. ✅ Start ngrok tunnel
4. ✅ Display URL to configure in @botfather

Then just:
1. Open @botfather in Bale
2. Send `/setminiapp` and enter the displayed URL
3. Open your bot and test!

## Manual Steps

### 1. Start Services
```bash
docker-compose up -d
```

### 2. Expose to Internet
```bash
ngrok http 8000
# Copy the HTTPS URL
```

### 3. Configure Bot
Open @botfather in Bale:
```
/setminiapp
# Select your bot
# Enter: https://your-ngrok-url.ngrok.io/miniapp
```

### 4. Test
Open your bot in Bale → Click menu button → Miniapp loads!

## Architecture

### Production Mode (Default)
```
docker-compose up
  ↓
Dockerfile builds frontend (npm run build)
  ↓
Static files copied to /app/src/sootak/app/static/
  ↓
Backend serves at http://localhost:8000/miniapp
  ↓
ngrok exposes to https://xxx.ngrok.io/miniapp
  ↓
Bale loads miniapp in iframe
```

### Development Mode (Hot-Reload)
```bash
docker-compose -f docker-compose.yml -f docker-compose.dev.yml up
```

This adds a frontend dev server at port 3000 with hot-reload for active development.

## Key Files

- **`Dockerfile`**: Multi-stage build with frontend builder
- **`docker-compose.yml`**: Production-like setup (frontend built into image)
- **`docker-compose.dev.yml`**: Development override (adds hot-reload server)
- **`scripts/test_in_bale.sh`**: Automated testing helper
- **`docs/testing-miniapp-in-bale.md`**: Complete testing guide

## Troubleshooting

### Miniapp not loading
```bash
# Check if frontend was built
docker-compose exec app ls -la /app/src/sootak/app/static/

# If empty, rebuild
docker-compose build app
docker-compose up -d
```

### ngrok URL changed
```bash
# Get new URL
curl -s http://localhost:4040/api/tunnels | grep -o 'https://[^"]*\.ngrok[^"]*'

# Update in @botfather
/setminiapp
# Enter new URL
```

### Backend errors
```bash
# View logs
docker-compose logs -f app

# Restart
docker-compose restart app
```

## Complete Documentation

For detailed instructions, debugging tips, and advanced topics:
- **[Complete Testing Guide](docs/testing-miniapp-in-bale.md)** - Step-by-step with screenshots
- **[Bale Requirements](docs/bale-miniapp-requirements.md)** - All Bale miniapp requirements
- **[Quick Start](QUICK_START.md)** - Local development guide
- **[Deployment](DEPLOYMENT_READY_SUMMARY.md)** - Production deployment

## Development Workflow

### Making Frontend Changes

**Option A: Production Mode** (test what users will see)
```bash
# Edit code
# Rebuild image
docker-compose build app
docker-compose up -d app
# Test at http://localhost:8000/miniapp
```

**Option B: Dev Mode** (faster iteration)
```bash
# Start with dev override
docker-compose -f docker-compose.yml -f docker-compose.dev.yml up -d

# Edit code
# Changes auto-reload at http://localhost:3000

# When ready, test production build
docker-compose build app
docker-compose up -d app
```

### Making Backend Changes
```bash
# Edit code
docker-compose restart app
# Test at http://localhost:8000
```

## Why This Approach?

### ✅ Production-Ready
- Frontend is built into Docker image (same as production)
- No separate frontend service in production
- Efficient layer caching

### ✅ Fast Development
- Dev mode provides hot-reload when needed
- Production mode for final testing
- Clear separation of concerns

### ✅ Easy Testing
- One command to start testing in Bale
- Helper script automates the boring parts
- Clear instructions for manual testing

## Next Steps

1. **Test locally**: `docker-compose up`
2. **Test in Bale**: `./scripts/test_in_bale.sh`
3. **Deploy**: See [DEPLOYMENT_READY_SUMMARY.md](DEPLOYMENT_READY_SUMMARY.md)

## Support

- Check logs: `docker-compose logs -f`
- Verify health: `curl http://localhost:8000/health`
- Test miniapp: `curl http://localhost:8000/miniapp`
- ngrok dashboard: `http://localhost:4040`
