import { defineConfig, devices } from '@playwright/test';

/**
 * Browser e2e for the MiniApp.
 *
 * Serves the production build (VITE_BASE=/) via `vite preview` and drives a
 * real Chromium. The only mocked boundary is the backend HTTP API, fulfilled
 * via route interception with contract-shaped fixtures (the same shapes the
 * FastAPI serializers emit); rendering, routing, and auth-flow logic are the
 * real built app.
 */
export default defineConfig({
  testDir: './e2e',
  timeout: 60_000,
  workers: 1,
  reporter: 'list',
  use: {
    baseURL: 'http://127.0.0.1:4173',
    trace: 'retain-on-failure',
  },
  projects: [
    {
      name: 'chromium-mobile',
      use: { ...devices['Pixel 7'], viewport: { width: 390, height: 844 } },
    },
  ],
  webServer: {
    command: 'VITE_BASE=/ npm run build && VITE_BASE=/ npm run preview -- --port 4173 --host 127.0.0.1',
    url: 'http://127.0.0.1:4173/',
    timeout: 300_000,
    reuseExistingServer: false,
  },
});
