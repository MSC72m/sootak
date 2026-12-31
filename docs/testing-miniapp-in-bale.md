# Testing Miniapp in Bale - Complete Guide

This guide shows you how to test your miniapp inside Bale messenger on your local machine.

## Overview

To test the miniapp in Bale, you need to:
1. Run your backend locally with Docker Compose
2. Expose it to the internet using a tunnel (ngrok/cloudflare/etc)
3. Configure your Bale bot to use the tunnel URL
4. Open the bot in Bale and test

## Prerequisites

- Docker and Docker Compose installed
- Bale bot token (get from [@botfather](https://t.me/botfather))
- A tunneling tool (ngrok recommended)

## Step 1: Setup Environment

```bash
# Clone repository
git clone <your-repo>
cd sootak

# Copy environment file
cp .env.example .env

# Edit .env and set your bot token
nano .env
```

Set these in `.env`:
```bash
BALE_BOT_TOKEN=your_bot_token_here
ASR_API_KEY=your_openai_key_here  # or other ASR provider
```

## Step 2: Build and Run Services

### Option A: Production-like (Recommended for Bale Testing)

This builds the frontend into the Docker image, just like production:

```bash
# Build the image (includes frontend build)
docker-compose build

# Start all services
docker-compose up

# Or run in background
docker-compose up -d

# Check logs
docker-compose logs -f app
```

The miniapp will be available at: **http://localhost:8000/miniapp**

### Option B: Development Mode (For Frontend Development)

If you're actively developing the frontend and want hot-reload:

```bash
# Start with dev override
docker-compose -f docker-compose.yml -f docker-compose.dev.yml up

# Frontend dev server: http://localhost:3000
# Backend + built miniapp: http://localhost:8000/miniapp
```

## Step 3: Expose to Internet with Tunnel

You need to expose your local server to the internet so Bale can access it.

### Using ngrok (Recommended)

#### Install ngrok
```bash
# macOS
brew install ngrok

# Linux
curl -s https://ngrok-agent.s3.amazonaws.com/ngrok.asc | \
  sudo tee /etc/apt/trusted.gpg.d/ngrok.asc >/dev/null && \
  echo "deb https://ngrok-agent.s3.amazonaws.com buster main" | \
  sudo tee /etc/apt/sources.list.d/ngrok.list && \
  sudo apt update && sudo apt install ngrok

# Or download from https://ngrok.com/download
```

#### Run ngrok
```bash
# Start tunnel to port 8000
ngrok http 8000

# You'll see output like:
# Forwarding  https://abc123.ngrok.io -> http://localhost:8000
```

**Copy the HTTPS URL** (e.g., `https://abc123.ngrok.io`)

### Using Cloudflare Tunnel (Alternative)

```bash
# Install cloudflared
brew install cloudflare/cloudflare/cloudflared

# Run tunnel
cloudflared tunnel --url http://localhost:8000

# Copy the HTTPS URL from output
```

### Using localtunnel (Alternative)

```bash
# Install
npm install -g localtunnel

# Run tunnel
lt --port 8000

# Copy the URL from output
```

## Step 4: Configure Bale Bot

Open Bale and find [@botfather](https://t.me/botfather)

### Set Miniapp URL

```
/setminiapp
# Select your bot
# Enter: https://your-tunnel-url.ngrok.io/miniapp
```

### Set Menu Button (Optional)

```
/setmenubutton
# Select your bot
# Enter button text: مینی‌اپ سوتک
# Enter URL: https://your-tunnel-url.ngrok.io/miniapp
```

### Set Commands (Optional)

```
/setcommands
# Select your bot
# Enter:
app - باز کردن مینی‌اپ
balance - موجودی حساب
plans - مشاهده پلن‌ها
```

## Step 5: Test in Bale

### On Mobile (Android/iOS)

1. Open Bale app
2. Search for your bot
3. Start chat with bot
4. Click the **menu button** (bottom left, next to message input)
5. Miniapp should open in iframe

### On Web

1. Open [web.bale.ai](https://web.bale.ai)
2. Search for your bot
3. Start chat
4. Click menu button
5. Miniapp opens in iframe

### Direct Link

Share this link to test:
```
https://ble.ir/your_bot_username?startapp
```

## Step 6: Debug and Monitor

### View Backend Logs

```bash
# All services
docker-compose logs -f

# Just backend
docker-compose logs -f app

# Just worker
docker-compose logs -f worker
```

### Check Miniapp is Accessible

```bash
# Test locally
curl http://localhost:8000/miniapp

# Test via tunnel
curl https://your-tunnel-url.ngrok.io/miniapp

# Should return HTML with Bale SDK script
```

### Debug in Bale Mobile (Android)

1. Open Bale settings
2. Long press on version number (bottom of settings)
3. Enable "Send logs"
4. Select "Enable WebView debugging"
5. Connect phone to computer via USB
6. Open Chrome on computer
7. Go to `chrome://inspect`
8. Find your device and WebView
9. Click "Inspect" to open DevTools

### Debug in Bale Web

1. Open miniapp in Bale web
2. Press F12 to open DevTools
3. Check Console for errors
4. Check Network tab for API calls
5. Check Application tab for storage

### Common Issues

#### Miniapp doesn't load
- Check ngrok is running: `curl https://your-url.ngrok.io/miniapp`
- Check backend logs: `docker-compose logs app`
- Verify bot configuration in @botfather
- Check CSP headers in browser DevTools

#### "Failed to load resource" errors
- Check CORS settings
- Verify API endpoints are accessible
- Check network tab in DevTools

#### Authentication fails
- Check `BALE_BOT_TOKEN` in `.env`
- Verify init data validation in backend logs
- Check auth endpoint: `curl http://localhost:8000/v1/miniapp/auth/init`

#### Payment doesn't work
- Check payment gateway configuration
- Verify webhook URLs are accessible via tunnel
- Check payment logs in backend

## Step 7: Test Checklist

Use this checklist to verify everything works:

### Basic Functionality
- [ ] Miniapp loads in Bale mobile
- [ ] Miniapp loads in Bale web
- [ ] Back button works (navigates within app)
- [ ] Close button works (closes miniapp)
- [ ] Theme matches Bale theme (light/dark)

### Authentication
- [ ] User is automatically authenticated
- [ ] User info is displayed correctly
- [ ] Auth token is valid

### UI/UX
- [ ] Responsive on mobile
- [ ] RTL layout works correctly
- [ ] Persian text displays properly
- [ ] Icons and images load
- [ ] Animations are smooth

### Features
- [ ] Balance view shows correct data
- [ ] Plans view loads available plans
- [ ] Purchase flow works end-to-end
- [ ] Transaction history displays
- [ ] Usage tracking works

### API Integration
- [ ] All API calls succeed
- [ ] Error messages display correctly
- [ ] Loading states work
- [ ] Data refreshes properly

### Payment (if applicable)
- [ ] Payment gateway loads
- [ ] Payment completes successfully
- [ ] Balance updates after payment
- [ ] Receipt/confirmation shows

## Development Workflow

### Making Changes

1. **Backend changes**:
   ```bash
   # Edit Python code
   # Restart backend
   docker-compose restart app
   ```

2. **Frontend changes** (production mode):
   ```bash
   # Edit frontend code
   # Rebuild image
   docker-compose build app
   docker-compose up -d app
   ```

3. **Frontend changes** (dev mode):
   ```bash
   # Edit frontend code
   # Changes auto-reload at http://localhost:3000
   # Test in browser first, then in Bale
   ```

### Testing Flow

1. Test in browser first: `http://localhost:8000/miniapp`
2. If it works, test via tunnel: `https://your-url.ngrok.io/miniapp`
3. If tunnel works, test in Bale
4. Debug using browser DevTools or Chrome inspect

## Production Deployment

Once testing is complete:

1. **Build production image**:
   ```bash
   docker build -t sootak:latest .
   ```

2. **Deploy to server**:
   ```bash
   # Push to registry
   docker push your-registry/sootak:latest
   
   # Or use CI/CD
   git tag v1.0.0
   git push origin v1.0.0
   ```

3. **Update bot configuration**:
   ```
   /setminiapp
   # Enter production URL: https://yourdomain.com/miniapp
   ```

## Tips and Best Practices

### Keep ngrok Running
- ngrok URLs change when you restart
- Use `ngrok http 8000 --region=eu` for better latency
- Consider ngrok paid plan for stable URLs

### Use Environment Variables
```bash
# Set tunnel URL dynamically
export BALE_MINIAPP_URL=https://abc123.ngrok.io/miniapp
docker-compose up
```

### Test on Real Devices
- Test on actual phones, not just emulators
- Test on different screen sizes
- Test on both Android and iOS if possible

### Monitor Performance
- Check API response times
- Monitor memory usage
- Watch for console errors
- Check network requests

### Security
- Never commit `.env` file
- Use HTTPS tunnel (ngrok provides this)
- Validate all user input
- Check CSP headers are correct

## Troubleshooting

### ngrok session expired
```bash
# Restart ngrok
ngrok http 8000

# Update bot configuration with new URL
```

### Port already in use
```bash
# Stop existing services
docker-compose down

# Or change port
docker-compose up -d
```

### Frontend not building
```bash
# Check frontend directory
ls src/sootak/modules/miniapp/frontend/

# Build manually to see errors
cd src/sootak/modules/miniapp/frontend
npm install
npm run build
```

### Database issues
```bash
# Reset database
docker-compose down -v
docker-compose up -d postgres
docker-compose exec app alembic upgrade heads
```

## Additional Resources

- [Bale Miniapp Documentation](https://docs.bale.ai/miniapp)
- [ngrok Documentation](https://ngrok.com/docs)
- [Chrome DevTools Remote Debugging](https://developer.chrome.com/docs/devtools/remote-debugging/)
- [Bale Bot API](https://docs.bale.ai/)

## Quick Reference

```bash
# Start services
docker-compose up -d

# Start with frontend dev mode
docker-compose -f docker-compose.yml -f docker-compose.dev.yml up -d

# Expose to internet
ngrok http 8000

# View logs
docker-compose logs -f app

# Restart backend
docker-compose restart app

# Rebuild everything
docker-compose build
docker-compose up -d

# Stop everything
docker-compose down
```

## Support

If you encounter issues:
1. Check logs: `docker-compose logs`
2. Verify tunnel is working: `curl https://your-url.ngrok.io/health`
3. Check bot configuration in @botfather
4. Review browser console for errors
5. Check backend API responses

## Telegram (same flow)

The identical MiniApp build runs inside Telegram:

1. Create the bot with [@BotFather](https://t.me/BotFather), copy its token.
2. Set `TELEGRAM_BOT_TOKEN` (and optionally `TELEGRAM_MINIAPP_URL`) in `.env`.
3. Start with the profile: `docker compose --profile telegram up -d --build`
   (core services from Step 2 still apply; expose port 8000 via your tunnel).
4. In BotFather, attach the MiniApp: `/mybots` → your bot → Bot Settings →
   Menu Button (or send `/app` in chat, which deep-links with the current
   transcription context). The WebApp SDK auto-detects Telegram and the
   exchange endpoint validates Telegram initData.
5. Files over the Bot API's 20 MiB download ceiling are rejected in chat
   with a MiniApp upload deep-link — test the upload view from there.
