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

const vendorChunks: Record<string, string[]> = {
  'vendor-react': ['react', 'react-dom', 'react-router-dom'],
  'vendor-editor': ['@toast-ui/editor', '@toast-ui/toastmark', 'prosemirror-'],
  'vendor-markdown': ['react-markdown', 'remark-gfm', 'remark-math', 'rehype-katex', 'rehype-highlight', 'katex'],
  'vendor-offline': ['dexie', 'dexie-react-hooks', 'zustand'],
}

function isPackageImport(id: string, pkg: string) {
  const normalized = id.replace(/\\/g, '/')
  return normalized.includes(`/node_modules/${pkg}/`) || normalized.endsWith(`/node_modules/${pkg}`)
}

// https://vitejs.dev/config/
export default defineConfig({
  plugins: [uiI18nTransformPlugin(), react()],
  test: {
    environment: 'jsdom',
  },
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
  build: {
    chunkSizeWarningLimit: 1200,
    rollupOptions: {
      output: {
        manualChunks(id) {
          for (const [chunkName, packages] of Object.entries(vendorChunks)) {
            if (packages.some((pkg) => isPackageImport(id, pkg))) {
              return chunkName
            }
          }
          return undefined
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
