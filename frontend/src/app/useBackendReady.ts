import { useEffect, useState } from 'react'
import { getDesktopBridge } from '../services/desktopBridge'

/**
 * Polls /health until the backend answers. The desktop shell starts the
 * backend alongside the window, so first paint can precede the API.
 * Browsers talk to a deployed API directly and never wait on a local service.
 */
export function useBackendReady(): { ready: boolean; attempts: number } {
  const isDesktop = getDesktopBridge() !== null
  const [ready, setReady] = useState(() => !isDesktop)
  const [attempts, setAttempts] = useState(0)

  useEffect(() => {
    if (!isDesktop || ready) return
    let cancelled = false
    let inFlight = false
    let timer = 0
    const poll = async (n: number) => {
      if (cancelled || inFlight) return
      inFlight = true
      try {
        const res = await fetch('/health', { cache: 'no-store' })
        if (res.ok) {
          if (!cancelled) setReady(true)
          return
        }
      } catch {
        // backend not reachable yet
      } finally {
        inFlight = false
      }
      if (cancelled) return
      setAttempts(n + 1)
      timer = window.setTimeout(() => void poll(n + 1), n < 5 ? 1000 : 2500)
    }
    const onOnline = () => {
      window.clearTimeout(timer)
      void poll(0)
    }
    window.addEventListener('online', onOnline)
    void poll(0)
    return () => {
      cancelled = true
      window.clearTimeout(timer)
      window.removeEventListener('online', onOnline)
    }
  }, [isDesktop, ready])

  return { ready, attempts }
}
