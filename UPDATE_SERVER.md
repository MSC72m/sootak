# Server Update Instructions

After pushing changes and GitHub builds the new image, run these commands on the server:

```bash
# SSH to server
ssh dev0@dev-personal0

# Go to project directory
cd /opt/apps/sootak

# Pull latest code and image
git pull origin main
echo '09914933803M' | sudo -S docker compose pull app

# Restart services
echo '09914933803M' | sudo -S docker compose up -d

# Extract frontend from Docker image
echo '09914933803M' | sudo -S mkdir -p /var/www/sootak-frontend
echo '09914933803M' | sudo -S docker compose exec app sh -c "cd /app/src/sootak/app/static && tar cf - ." | sudo tar xf - -C /var/www/sootak-frontend/

# Update nginx config
echo '09914933803M' | sudo -S tee /etc/nginx/sites-available/sootak > /dev/null << 'EOF'
upstream backend {
    server 127.0.0.1:8000;
}

server {
    listen 80;
    server_name api.sootakai.ir;
    return 301 https://$server_name$request_uri;
}

server {
    listen 443 ssl http2;
    server_name api.sootakai.ir;

    ssl_certificate /etc/letsencrypt/live/api.sootakai.ir/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/api.sootakai.ir/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_ciphers HIGH:!aNULL:!MD5;
    ssl_prefer_server_ciphers on;

    add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;
    add_header X-Content-Type-Options "nosniff" always;
    add_header X-XSS-Protection "1; mode=block" always;

    gzip on;
    gzip_vary on;
    gzip_types text/plain text/css text/javascript application/javascript application/json;

    location /health {
        proxy_pass http://backend/health;
        access_log off;
    }

    location /v1/ {
        proxy_pass http://backend;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }

    location / {
        root /var/www/sootak-frontend;
        try_files $uri $uri/ /index.html;
    }
}
EOF

# Test and reload nginx
echo '09914933803M' | sudo -S nginx -t
echo '09914933803M' | sudo -S systemctl reload nginx

# Test
curl http://localhost:8000/health
curl -I https://api.sootakai.ir/
```

Done!
