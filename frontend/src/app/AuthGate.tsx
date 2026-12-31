import { Suspense, lazy, useEffect, type ReactNode } from 'react'
import { Navigate, useLocation } from 'react-router-dom'
import { useAuthStore, readValidOfflineUserSnapshot } from '../stores/authStore'
import { getDesktopBridge } from '../services/desktopBridge'
import { Spinner } from '../ui/controls'
import { Wordmark } from '../ui/brand'

const LandingPage = lazy(() => import('../features/landing/LandingPage').then(m => ({ default: m.LandingPage })))

/** Guards the authenticated app; restores the cookie session on first load. */
export function AuthGate({ children }: { children: ReactNode }) {
  const { isAuthenticated, isLoading, checkAuth } = useAuthStore()
  const location = useLocation()

  useEffect(() => {
    void checkAuth()
  }, [checkAuth])

  if (isLoading) {
    if (readValidOfflineUserSnapshot()) {
      // A cached snapshot is enough to paint the app immediately; checkAuth keeps
      // validating in the background and a 401 still falls through to /login.
      return <>{children}</>
    }
    return (
      <div
        role="status"
        aria-label="正在恢复登录状态"
        style={{ display: 'grid', placeItems: 'center', height: '100dvh', background: 'var(--mx-canvas)' }}
      >
        <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 18, color: 'var(--mx-text-3)' }}>
          <Wordmark tile={34} />
          <Spinner size={18} />
        </div>
      </div>
    )
  }

  if (!isAuthenticated) {
    if (location.pathname === '/' && !getDesktopBridge()) {
      return (
        <Suspense fallback={null}>
          <LandingPage />
        </Suspense>
      )
    }
    const from = `${location.pathname}${location.search}`
    return <Navigate to="/login" replace state={from !== '/' ? { from } : undefined} />
  }

  return <>{children}</>
}
