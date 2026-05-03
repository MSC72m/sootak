# VPS Deployment Guide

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
docker-compose exec app alembic upgrade head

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
