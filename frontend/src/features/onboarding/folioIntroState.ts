import { getDesktopBridge } from '../../services/desktopBridge'

export const WEB_INTRO_SEEN_KEY = 'maieutor_intro_seen_v1'
const SKIP_INTRO_ROUTES = ['/welcome', '/oauth/consent', '/reset-password', '/verify-email', '/privacy']

export function shouldShowWebFolioIntro(pathname: string, search = ''): boolean {
  const params = new URLSearchParams(search)
  if (params.get('intro') === '1') return true
  if (params.get('intro') === '0') return false

  // Desktop Electron already plays the native 0ms splash before the app mounts.
  if (getDesktopBridge()) return false

  // Never block the public landing page (now redirects to /today), the coach home,
  // standalone auth/legal flows, or automated headless runs.
  if (pathname === '/' || pathname === '/today' || pathname === '/coach' || SKIP_INTRO_ROUTES.some(prefix => pathname.startsWith(prefix))) return false
  if (typeof navigator !== 'undefined' && navigator.webdriver) return false

  try {
    return localStorage.getItem(WEB_INTRO_SEEN_KEY) !== '1'
  } catch {
    return false
  }
}

export function markWebFolioIntroSeen(): void {
  try {
    localStorage.setItem(WEB_INTRO_SEEN_KEY, '1')
  } catch {
    // ignore restricted storage contexts
  }
}

type ReplayListener = () => void
const replayListeners = new Set<ReplayListener>()

export function subscribeFolioReplay(listener: ReplayListener): () => void {
  replayListeners.add(listener)
  return () => {
    replayListeners.delete(listener)
  }
}

export function requestReplayFolioIntro(): void {
  for (const listener of replayListeners) listener()
}
