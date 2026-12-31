import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import path from 'path'
import { uiI18nTransformPlugin } from './scripts/uiI18nTransform.mjs'

// Local development can point the UI at an independently started backend
// without changing the repository default or touching another service on 8000.
const apiProxyTarget = process.env.MNEMOX_API_PROXY_TARGET || 'http://127.0.0.1:8000'
// The dev server proxies /api from loopback, so exposing it would hand remote
// visitors the backend's local-only privileges. Opt in explicitly if needed,
// e.g. MNEMOX_DEV_HOST=0.0.0.0 MNEMOX_DEV_ALLOWED_HOSTS=.example.test
const devHost = process.env.MNEMOX_DEV_HOST || '127.0.0.1'
const devAllowedHosts = (process.env.MNEMOX_DEV_ALLOWED_HOSTS || '')
  .split(',')
  .map((host) => host.trim())
  .filter(Boolean)

// https://vitejs.dev/config/
export default defineConfig({
  plugins: [uiI18nTransformPlugin(), react()],
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/i18n/testSetup.ts'],
  },
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
  build: {
    chunkSizeWarningLimit: 1200,
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [
            {
              name: 'vendor-react',
              test: /[\\/]node_modules[\\/](?:react|react-dom|react-router|react-router-dom|scheduler)(?:[\\/]|$)/,
              priority: 40,
            },
            {
              name: 'vendor-icons',
              test: /[\\/]node_modules[\\/]lucide-react(?:[\\/]|$)/,
              priority: 35,
            },
            {
              name: 'vendor-state',
              test: /[\\/]node_modules[\\/]zustand(?:[\\/]|$)/,
              priority: 30,
            },
            {
              name: 'vendor-db',
              test: /[\\/]node_modules[\\/](?:dexie|dexie-react-hooks)(?:[\\/]|$)/,
              priority: 29,
            },
            {
              name: 'vendor-markdown',
              test: /[\\/]node_modules[\\/](?:react-markdown|remark-gfm|remark-math|rehype-katex|rehype-highlight|katex)(?:[\\/]|$)/,
              priority: 20,
            },
            {
              name: 'vendor-editor',
              test: /[\\/]node_modules[\\/](?:@toast-ui[\\/](?:editor|toastmark)|prosemirror-[^\\/]+)(?:[\\/]|$)/,
              priority: 10,
            },
          ],
        },
      },
    },
  },
  server: {
    host: devHost,
    allowedHosts: devAllowedHosts,
    port: 5173,
    proxy: {
      '/health': {
        target: apiProxyTarget,
        changeOrigin: true,
      },
      '/api': {
        target: apiProxyTarget,
        changeOrigin: true,
      },
    },
  },
})
