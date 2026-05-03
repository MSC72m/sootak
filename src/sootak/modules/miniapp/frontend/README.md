# Sootak Mini App Frontend

React + TypeScript mini app for Bale messenger with Persian/RTL support.

## Quick Start

### Development
```bash
npm install
npm run dev
```
Open http://localhost:3000

### Production Build
```bash
npm run build
```
Output in `dist/` directory.

### Preview Production
```bash
npm run preview
```

## Environment Variables

Create `.env` file:
```env
VITE_API_BASE_URL=http://localhost:8000
```

## Features

- ✅ Bale WebApp SDK integration
- ✅ JWT authentication
- ✅ Persian/RTL layout
- ✅ Credit balance management
- ✅ Usage history
- ✅ Subscription plans
- ✅ Transaction history
- ✅ Payment integration (Zarinpal, Bale Wallet)
- ✅ Responsive design (320px-768px)

## Tech Stack

- React 19.2.5
- TypeScript 6.0.2
- Vite 8.0.10
- React Router DOM
- Vazir Persian font

## Project Structure

```
src/
├── components/     # Reusable UI components
├── contexts/       # React contexts (Auth)
├── services/       # API client, Bale SDK
├── utils/          # Persian formatting utilities
├── views/          # Page components
├── App.tsx         # Main app with routing
└── main.tsx        # Entry point
```

## Available Scripts

- `npm run dev` - Start development server
- `npm run build` - Build for production
- `npm run preview` - Preview production build
- `npm run lint` - Run ESLint

## Backend Integration

Requires backend API running on `http://localhost:8000` (or configured URL).

API endpoints:
- `POST /v1/miniapp/auth/exchange` - Authentication
- `GET /v1/miniapp/balance` - Get balance
- `GET /v1/miniapp/usage` - Get usage history
- `GET /v1/miniapp/plans` - Get plans
- `GET /v1/miniapp/transactions` - Get transactions
- `POST /v1/miniapp/purchase/initiate` - Initiate purchase

## Deployment

1. Build: `npm run build`
2. Upload `dist/` to CDN
3. Configure SPA routing (redirect all to index.html)
4. Set production `VITE_API_BASE_URL`
5. Enable HTTPS

## License

Proprietary - Sootak
