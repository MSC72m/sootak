# VPS Deployment Guide

## TL;DR - Fastest Way to Deploy

```bash
# 1. Get your VPS IP (e.g., 192.168.1.1)
# 2. SSH into VPS
ssh user@YOUR_VPS_IP

# 3. One-command setup
curl -fsSL https://get.docker.com | sh && \
git clone <your-repo> && cd sootak && \
cp .env.example .env && \
echo "BALE_BOT_TOKEN=your_token" >> .env && \
echo "BALE_MINIAPP_URL=http://$(curl -s ifconfig.me):8000/miniapp" >> .env && \
docker-compose up -d

# 4. Configure bot in Bale
# Open @botfather: /setminiapp
# Enter: http://YOUR_VPS_IP:8000/miniapp

# Done! 🎉
```

**Want HTTPS?** Use nip.io (see Option C below) - it's free and takes 15 minutes!

---

## Quick Start: IP Address (No Domain Needed!)

You can deploy with just an IP address. A domain is optional and can be added later.

### Option A: Deploy with IP Address (Simplest)

**Pros**: No domain needed, works immediately
**Cons**: No HTTPS (Bale requires HTTPS for production miniapps)

For testing and development, you can use HTTP with IP:

```bash
# 1. SSH into VPS
ssh user@YOUR_VPS_IP

# 2. Install Docker
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker $USER
# Log out and back in for group changes

# 3. Clone and setup
git clone <your-repo>
cd sootak
cp .env.example .env
nano .env
```

Configure `.env`:
```bash
BALE_BOT_TOKEN=your_bot_token
ASR_API_KEY=your_openai_key
BALE_MINIAPP_URL=http://YOUR_VPS_IP:8000/miniapp
APP_ENV=production
APP_DEBUG=false
```

```bash
# 4. Build and run
docker-compose build
docker-compose up -d

# 5. Test
curl http://YOUR_VPS_IP:8000/health
curl http://YOUR_VPS_IP:8000/miniapp
```

**Configure Bale Bot**:
```
Open @botfather in Bale:
/setminiapp
# Enter: http://YOUR_VPS_IP:8000/miniapp
```

⚠️ **Important**: Bale may require HTTPS for production miniapps. For testing, HTTP works, but for production you'll need Option B or C.

### Option B: IP with Self-Signed SSL (For Testing)

If Bale requires HTTPS but you don't have a domain yet:

```bash
# Generate self-signed certificate
sudo apt install nginx
sudo mkdir -p /etc/nginx/ssl
sudo openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
  -keyout /etc/nginx/ssl/nginx.key \
  -out /etc/nginx/ssl/nginx.crt \
  -subj "/CN=YOUR_VPS_IP"

# Configure Nginx
sudo nano /etc/nginx/sites-available/sootak
```

Add:
```nginx
server {
    listen 443 ssl;
    server_name YOUR_VPS_IP;

    ssl_certificate /etc/nginx/ssl/nginx.crt;
    ssl_certificate_key /etc/nginx/ssl/nginx.key;

    location / {
        proxy_pass http://localhost:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

```bash
sudo ln -s /etc/nginx/sites-available/sootak /etc/nginx/sites-enabled/
sudo nginx -t
sudo systemctl restart nginx

# Update .env
nano .env
# Change: BALE_MINIAPP_URL=https://YOUR_VPS_IP/miniapp

# Restart app
docker-compose restart app
```

**Configure Bale Bot**:
```
/setminiapp
# Enter: https://YOUR_VPS_IP/miniapp
```

⚠️ **Note**: Self-signed certificates will show security warnings in browsers, but Bale bot should accept them.

### Option C: Free Domain with SSL (Recommended for Production)

Use a free service like:
- **nip.io**: Automatic DNS for any IP
  - Format: `YOUR_IP.nip.io` (e.g., `192.168.1.1.nip.io`)
  - No registration needed!
  
- **sslip.io**: Similar to nip.io
  - Format: `YOUR_IP.sslip.io`

**Using nip.io**:
```bash
# Your automatic domain
DOMAIN="YOUR_VPS_IP.nip.io"  # e.g., 192.168.1.1.nip.io

# Install Nginx and Certbot
sudo apt install nginx certbot python3-certbot-nginx

# Configure Nginx
sudo nano /etc/nginx/sites-available/sootak
```

Add:
```nginx
server {
    listen 80;
    server_name YOUR_VPS_IP.nip.io;

    location / {
        proxy_pass http://localhost:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

```bash
sudo ln -s /etc/nginx/sites-available/sootak /etc/nginx/sites-enabled/
sudo nginx -t
sudo systemctl reload nginx

# Get SSL certificate (Let's Encrypt works with nip.io!)
sudo certbot --nginx -d YOUR_VPS_IP.nip.io

# Update .env
nano .env
# Change: BALE_MINIAPP_URL=https://YOUR_VPS_IP.nip.io/miniapp

# Restart app
docker-compose restart app
```

**Configure Bale Bot**:
```
/setminiapp
# Enter: https://YOUR_VPS_IP.nip.io/miniapp
```

✅ **This gives you free HTTPS without buying a domain!**

## Comparison: Which Option Should I Use?

| Option | Setup Time | Cost | HTTPS | Production Ready | Best For |
|--------|-----------|------|-------|------------------|----------|
| **A: IP Only** | 5 min | Free | ❌ No | ❌ Testing only | Quick local testing |
| **B: IP + Self-Signed SSL** | 10 min | Free | ⚠️ Yes (warnings) | ⚠️ Maybe | Testing HTTPS |
| **C: nip.io + Let's Encrypt** | 15 min | Free | ✅ Yes | ✅ Yes | **Recommended!** |
| **D: Your Domain** | 20 min | Domain cost | ✅ Yes | ✅ Yes | Production |

**Recommendation**: Use **Option C (nip.io)** - it's free, has real SSL, and works perfectly for production!

## You Have a Domain? Perfect! No ngrok Needed!

If you have a VPS and domain, you can deploy directly. ngrok is only for local testing.

## Quick Deploy on VPS

### 1. Prerequisites
- VPS with Docker installed
- Domain pointing to your VPS (e.g., `yourdomain.com` → VPS IP)
- SSL certificate (use Let's Encrypt)

### 2. Setup on VPS

```bash
# SSH into your VPS
ssh user@your-vps-ip

# Install Docker if not installed
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker $USER

# Clone repository
git clone <your-repo>
cd sootak

# Create .env file
cp .env.example .env
nano .env
```

### 3. Configure Environment

Edit `.env`:
```bash
# Required
BALE_BOT_TOKEN=your_bot_token
ASR_API_KEY=your_openai_key

# Set your domain
BALE_MINIAPP_URL=https://yourdomain.com/miniapp

# Production settings
APP_ENV=production
APP_DEBUG=false
```

### 4. Build and Run

```bash
# Build the image (includes frontend)
docker-compose build

# Start services
docker-compose up -d

# Check logs
docker-compose logs -f app
```

### 5. Setup Nginx (Reverse Proxy)

```bash
# Install Nginx
sudo apt install nginx certbot python3-certbot-nginx

# Create Nginx config
sudo nano /etc/nginx/sites-available/sootak
```

Add this configuration:
```nginx
server {
    listen 80;
    server_name yourdomain.com;

    location / {
        proxy_pass http://localhost:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

Enable site:
```bash
sudo ln -s /etc/nginx/sites-available/sootak /etc/nginx/sites-enabled/
sudo nginx -t
sudo systemctl reload nginx
```

### 6. Get SSL Certificate

```bash
# Get Let's Encrypt certificate
sudo certbot --nginx -d yourdomain.com

# Auto-renewal is configured automatically
```

### 7. Configure Bale Bot

Open @botfather in Bale:
```
/setminiapp
# Select your bot
# Enter: https://yourdomain.com/miniapp
```

### 8. Test

```bash
# Check health
curl https://yourdomain.com/health

# Check miniapp
curl https://yourdomain.com/miniapp

# Open bot in Bale and test!
```

## That's It!

Your miniapp is now live at `https://yourdomain.com/miniapp`

## Updating

```bash
# Pull latest code
git pull

# Rebuild and restart
docker-compose build
docker-compose up -d

# Check logs
docker-compose logs -f app
```

## Monitoring

```bash
# View logs
docker-compose logs -f

# Check status
docker-compose ps

# Restart if needed
docker-compose restart app
```

## Troubleshooting

### Miniapp not loading
```bash
# Check if frontend was built
docker-compose exec app ls -la /app/src/sootak/app/static/

# Check Nginx
sudo nginx -t
sudo systemctl status nginx

# Check SSL
sudo certbot certificates
```

### Database issues
```bash
# Run migrations
docker-compose exec app alembic upgrade heads

# Check database
docker-compose exec postgres psql -U postgres -d sootak
```

### Backend errors
```bash
# View logs
docker-compose logs -f app

# Restart
docker-compose restart app
```

## Security Checklist

- [ ] SSL certificate installed
- [ ] Firewall configured (allow 80, 443, 22)
- [ ] `.env` file has secure values
- [ ] Database password changed from default
- [ ] RabbitMQ password changed from default
- [ ] Regular backups configured

## Firewall Setup

```bash
# UFW (Ubuntu)
sudo ufw allow 22/tcp
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw enable
```

## Backup

```bash
# Backup database
docker-compose exec postgres pg_dump -U postgres sootak > backup.sql

# Backup .env
cp .env .env.backup
```

## No ngrok Needed!

ngrok is only for:
- Testing locally before deploying
- Development without a domain

With a VPS and domain, you deploy directly!
