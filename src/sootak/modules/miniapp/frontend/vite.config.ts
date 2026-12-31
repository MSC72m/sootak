import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// https://vite.dev/config/
export default defineConfig({
  // Served by the API under /miniapp in Docker/production; override with
  // VITE_BASE=/ when deploying the bundle at a domain root (e.g. Pages).
  base: process.env.VITE_BASE || '/miniapp/',
  plugins: [react()],
  build: {
    outDir: 'dist',
    sourcemap: false,
  },
  server: {
    port: 3000,
    proxy: {
      '/v1': {
        target: 'http://localhost:8000',
        changeOrigin: true,
      },
    },
  },
})
