/// <reference types="vitest/config" />
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import path from 'node:path'

// MIXAI_API points the dev server at another backend, e.g. the live site to preview the public pages
const API = process.env.MIXAI_API || 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: { '@': path.resolve(import.meta.dirname, 'src') },
  },
  build: {
    // desktop workstation app; the main chunk is mostly React + Radix and loads once
    chunkSizeWarningLimit: 700,
    // keep the last build's chunks: a tab opened before a deploy still finds the files it asks for.
    // install-server.sh prunes anything older than two weeks
    emptyOutDir: false,
  },
  server: {
    port: 5173,
    strictPort: true,
    proxy: {
      '/api': {
        target: API,
        changeOrigin: true,
        // http-proxy buffers nothing by default, but compression middleware upstream
        // or an accept-encoding negotiation can still hold SSE frames; ask for identity.
        configure: (proxy) => {
          proxy.on('proxyReq', (req, incoming) => {
            if (incoming.url?.startsWith('/api/events')) {
              req.setHeader('accept-encoding', 'identity')
            }
          })
          proxy.on('proxyRes', (res) => {
            if (res.headers['content-type']?.includes('text/event-stream')) {
              res.headers['cache-control'] = 'no-cache, no-transform'
              res.headers['x-accel-buffering'] = 'no'
            }
          })
        },
      },
      '/media': { target: API, changeOrigin: true },
    },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./src/test/setup.ts'],
    css: false,
    exclude: ['e2e/**', 'node_modules/**'],
    // jsdom costs ~1.8 s to build; vmThreads builds it once per worker and still gives each file
    // its own module context, which took a full run from ~98 s to ~40 s
    pool: 'vmThreads',
    // the page-level tests drive whole studios through user-event and sit at 2-3 s on an idle
    // machine; 5 s wasn't enough headroom when the backend suite runs alongside
    testTimeout: 15_000,
  },
})
