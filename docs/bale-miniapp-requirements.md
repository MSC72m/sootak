# Bale Mini App Requirements Checklist

This document outlines the requirements for Bale mini app integration based on [Bale's official documentation](https://docs.bale.ai/miniapp).

## ✅ Implemented Requirements

### 1. Bale WebApp SDK Integration
- [x] SDK script included in HTML `<head>` before other scripts
- [x] Script source: `https://tapi.bale.ai/miniapp.js?3` (Telegram SDK also loaded from `https://telegram.org/js/telegram-web-app.js` for the shared build)
- [x] Location: `src/sootak/modules/miniapp/frontend/index.html`

### 2. Security Headers
- [x] Content-Security-Policy header with `frame-src https://*.bale.ai https://*.telegram.org`
- [x] Content-Security-Policy header with `frame-ancestors https://*.bale.ai https://*.telegram.org`
- [x] No `X-Frame-Options` header (removed to allow iframe embedding)
- [x] Implementation: `MiniAppCSPMiddleware` in `src/sootak/app/api/main.py`

### 3. Responsive Design
- [x] Mobile-first approach
- [x] Viewport meta tag configured: `width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no`
- [x] RTL support for Persian language

### 4. Theme Support
- [x] Access to `Bale.WebApp.themeParams` for dark/light mode
- [x] Dynamic theme color meta tag

### 5. Navigation
- [x] React Router with memory-based routing (in-memory routing)
- [x] Back navigation via in-app route buttons (platform BackButton is not used)
- [x] No browser history manipulation (required for web client compatibility)

## 📋 Configuration Requirements

### BotFather Setup
To enable the mini app, configure it via [@botfather](https://t.me/botfather):

1. **Main Mini App**: Set the primary entry point URL
   - Command: `/setminiapp`
   - URL format: `https://yourdomain.com/miniapp`

2. **Menu Button**: Configure the menu button to open mini app
   - Command: `/setmenubutton`
   - Set custom text and URL

3. **Direct Link Access**: Users can access via:
   - Direct link: `https://ble.ir/bot_username?startapp=<optional_param>`
   - Search page
   - Bot profile page
   - Chat menu button

### Environment Variables
```bash
# Backend
BALE_BOT_TOKEN=<your_bot_token>
BALE_API_BASE_URL=https://tapi.bale.ai
BALE_MINIAPP_URL=https://yourdomain.com/miniapp

# Frontend (for local dev)
VITE_API_BASE_URL=http://localhost:8000
```

## 🧪 Testing

### Local Testing with Docker Compose
```bash
# Start all services including frontend dev server
docker-compose up

# Frontend will be available at: http://localhost:3000
# Backend API at: http://localhost:8000
# Mini app at: http://localhost:8000/miniapp
```

### Testing in Bale

1. **Android Debug Mode**:
   - Long press on version in Bale settings
   - Enable "Send logs"
   - Select "Enable WebView debugging"
   - Follow [Chrome DevTools remote debugging](https://developer.chrome.com/docs/devtools/remote-debugging/)

2. **Web Version**: 
   - Open mini app in Bale web client
   - Use browser DevTools for debugging

3. **Check for Common Issues**:
   - Verify CSP headers allow Bale domains
   - Ensure no X-Frame-Options header is present
   - Test back button navigation
   - Verify theme switching works
   - Test on different screen sizes

## 🔐 Data Validation

### Init Data Verification
The mini app receives initialization data from Bale that must be validated on the backend:

```python
# Pseudo-code for validation
def validate_init_data(init_data: str, bot_token: str) -> bool:
    # Parse init_data (URL-encoded key-value pairs)
    # Extract hash
    # Create data-check-string (all fields except hash, sorted alphabetically)
    # Compute HMAC-SHA-256 with key = HMAC-SHA-256("WebAppData", bot_token)
    # Compare computed hash with received hash
    # Check auth_date is recent (prevent replay attacks)
```

Implementation: See `src/sootak/modules/auth/` for actual validation logic.

## 📱 Mini App Features

### Available Methods
- `Bale.WebApp.ready()` - Signal app is ready
- `Bale.WebApp.close()` - Close mini app
- `Bale.WebApp.expand()` - Expand to full height
- `Bale.WebApp.BackButton.show()` - Show back button
- `Bale.WebApp.BackButton.hide()` - Hide back button
- `Bale.WebApp.BackButton.onClick(callback)` - Handle back button clicks

### Available Data
- `Bale.WebApp.initData` - Initialization data (needs validation)
- `Bale.WebApp.initDataUnsafe` - Parsed init data (unsafe, validate on backend)
- `Bale.WebApp.themeParams` - Current theme colors
- `Bale.WebApp.colorScheme` - "light" or "dark"
- `Bale.WebApp.viewportHeight` - Current viewport height
- `Bale.WebApp.isExpanded` - Whether app is expanded

## 🚀 Deployment Checklist

Before deploying to production:

- [ ] Configure bot via @botfather
- [ ] Set BALE_MINIAPP_URL to production domain
- [ ] Verify CSP headers in production
- [ ] Test mini app in Bale mobile app
- [ ] Test mini app in Bale web client
- [ ] Verify data validation works
- [ ] Test payment flow (if applicable)
- [ ] Monitor error logs for CSP violations

## 📚 Additional Resources

- [Bale Mini App Documentation](https://docs.bale.ai/miniapp)
- [Bale Bot API](https://docs.bale.ai/)
- [Example Mini App](https://docs.bale.ai/miniapp#examples)
