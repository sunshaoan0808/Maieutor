import React from 'react'
import ReactDOM from 'react-dom/client'
import '@fontsource-variable/inter/wght.css'
import '@fontsource-variable/noto-serif-sc/wght.css'
import '@fontsource/jetbrains-mono/400.css'
import '@fontsource/jetbrains-mono/500.css'
import './design/tokens.css'
import './design/base.css'
import { installSpringTokens } from './design/springs'
import './stores/themeStore' // applies the theme attribute before first paint
import { ensureLocaleLoaded, getLocale } from './i18n' // applies the persisted language before first paint

installSpringTokens()
import App from './App'
import { ErrorBoundary, recoverStaleChunk } from './app/ErrorBoundary'

window.addEventListener('vite:preloadError', (event: Event) => {
  event.preventDefault()
  const failed = (event as Event & { payload?: unknown }).payload
  recoverStaleChunk(failed instanceof Error ? failed : new Error('preloadError'))
})

function mountApp() {
  ReactDOM.createRoot(document.getElementById('root')!).render(
    <React.StrictMode>
      <ErrorBoundary scope="app"><App /></ErrorBoundary>
    </React.StrictMode>,
  )
}

if (getLocale() === 'en-US') {
  void ensureLocaleLoaded('en-US').catch(() => undefined).finally(mountApp)
} else {
  mountApp()
}
