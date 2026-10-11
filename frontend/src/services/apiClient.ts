import { notify } from './notify'
import { captureApiSession, invalidateApiSession, type ApiSessionScope } from './sessionScope'
import { localeTag, tr } from '../i18n'

const TOKEN_KEY = 'study_assistant_token'
const CJK_MESSAGE = /[\u3400-\u9fff]/

function localizeSystemError(message: string, status?: number): string {
  if (localeTag() !== 'en-US' || !CJK_MESSAGE.test(message)) return message
  const translated = tr(message)
  if (!CJK_MESSAGE.test(translated)) return translated
  if (status === 401) return 'Your session has expired. Please sign in again.'
  if (status === 403) return 'You do not have permission to perform this action.'
  if (status === 404) return 'The requested item was not found.'
  if (status === 409) return 'This item changed or conflicts with another update. Refresh and try again.'
  if (status === 422) return 'Some fields are invalid. Check your input and try again.'
  if (status && status >= 500) return 'The server encountered an error. Please try again later.'
  return 'The request could not be processed. Please try again.'
}

export class ApiRequestError extends Error {
  status?: number
  code?: string
  detail?: unknown
  body?: string

  constructor(message: string, init: { status?: number; code?: string; detail?: unknown; body?: string } = {}) {
    super(localizeSystemError(message, init.status))
    this.name = 'ApiRequestError'
    this.status = init.status
    this.code = init.code
    this.detail = init.detail
    this.body = init.body
  }
}

function parseErrorBody(errorText: string): { message?: string; code?: string; detail?: unknown } {
  if (!errorText) return {}

  try {
    const parsed = JSON.parse(errorText)
    const detail = parsed?.detail
    if (typeof detail === 'string') {
      return { message: detail, detail }
    }
    if (detail && typeof detail === 'object') {
      return {
        message: typeof detail.message === 'string' ? detail.message : undefined,
        code: typeof detail.code === 'string' ? detail.code : undefined,
        detail,
      }
    }
    if (typeof parsed?.message === 'string') {
      return { message: parsed.message, detail: parsed }
    }
    if (typeof parsed?.error === 'string') {
      return { message: parsed.error, detail: parsed }
    }
    return { detail: parsed }
  } catch {
    return { message: errorText }
  }
}

/** The login page, remembering where to come back to (a full reload cannot carry router state). */
export function loginUrlFor(location: Pick<Location, 'pathname' | 'search'>): string {
  const here = `${location.pathname}${location.search}`
  return here && here !== '/' ? `/login?next=${encodeURIComponent(here)}` : '/login'
}

export function getApiErrorMessage(error: unknown, fallback: string): string {
  if (error instanceof ApiRequestError) {
    return error.message || localizeSystemError(fallback)
  }
  if (error instanceof Error) {
    const parsed = parseErrorBody(error.message)
    return localizeSystemError(parsed.message || error.message || fallback)
  }
  if (typeof error === 'string') {
    const parsed = parseErrorBody(error)
    return localizeSystemError(parsed.message || error || fallback)
  }
  return localizeSystemError(fallback)
}

export function getToken(): string | null {
  // Browser sessions are now HttpOnly cookies. Deliberately never expose the
  // token value to application JavaScript; this also clears the legacy token
  // left by older versions on the first authenticated interaction.
  return null
}

export function setToken(_token: string): void {
  localStorage.removeItem(TOKEN_KEY)
}

export function clearToken(): void {
  localStorage.removeItem(TOKEN_KEY)
}

export function withAuthQuery(url: string): string {
  if (!url.startsWith('/api/')) return url
  // Old image URLs may still contain a JWT query parameter. The browser now
  // sends the HttpOnly session cookie, so remove it before rendering or
  // saving another URL and avoid leaking credentials through logs/history.
  const parsed = new URL(url, window.location.origin)
  parsed.searchParams.delete('token')
  return `${parsed.pathname}${parsed.search}${parsed.hash}`
}

// ── Network status tracking ──

let _networkOnline = navigator.onLine

window.addEventListener('online', () => { _networkOnline = true })
window.addEventListener('offline', () => { _networkOnline = false })

/** Returns current network status (combines navigator.onLine with fetch error detection). */
export function isNetworkOnline(): boolean {
  return _networkOnline
}

let _redirecting = false
let _lastNetworkToastAt = 0

export async function apiFetch<T = any>(
  url: string,
  options: RequestInit = {},
  session: ApiSessionScope = captureApiSession(),
): Promise<T> {
  session.assertActive()
  const headers = new Headers(options.headers || {})
  headers.set('Accept-Language', localeTag())
  headers.set('X-Mnemox-Locale', localeTag())
  if (session.userId !== null) headers.set('X-Mnemox-User-Id', String(session.userId))
  const signal = options.signal
    ? AbortSignal.any([session.signal, options.signal])
    : session.signal

  // Set Content-Type for non-FormData requests
  if (options.body && !(options.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }

  let res: Response
  try {
    // Keep the fetch redirect behavior explicit while the browser attaches
    // the same-origin HttpOnly session cookie automatically.
    res = await fetch(url, { ...options, signal, headers, redirect: 'follow', credentials: 'same-origin' })
    session.assertActive()
  } catch (err) {
    // TypeError from fetch usually means network failure
    if (err instanceof TypeError) {
      _networkOnline = false
      const now = Date.now()
      if (now - _lastNetworkToastAt > 5000) {
        _lastNetworkToastAt = now
        notify.error('后端服务不可用，请确认 Mnemox 后端已启动')
      }
      throw new ApiRequestError('后端服务不可用，请确认 Mnemox 后端已启动', {
        code: 'NETWORK_ERROR',
        detail: err.message,
      })
    }
    throw err
  }

  // Successful fetch means network is reachable
  _networkOnline = true

  if (res.status === 401) {
    // Only clear token and redirect once, not for every concurrent request
    if (!_redirecting) {
      _redirecting = true
      clearToken()
      notify.warning('登录状态已过期，请重新登录')
      if (!window.location.pathname.startsWith('/login')) {
        window.location.href = loginUrlFor(window.location)
      }
      // Reset after a short delay so future real 401s still work
      setTimeout(() => { _redirecting = false }, 2000)
    }
  }

  if (!res.ok) {
    const errorText = await res.text()
    const parsed = parseErrorBody(errorText)
    session.assertActive()
    if (parsed.code === 'SESSION_USER_MISMATCH') invalidateApiSession()
    const error = new ApiRequestError(parsed.message || `HTTP ${res.status}`, {
      status: res.status,
      code: parsed.code,
      detail: parsed.detail,
      body: errorText,
    })
    if (res.status >= 500) {
      notify.error(`${error.message || '服务器错误'} (${res.status})`)
    }
    throw error
  }

  const result = res.status === 204 ? undefined : await res.json()
  session.assertActive()
  return result as T
}

/** Capture before any local I/O, so a delayed operation cannot use a new login. */
export function scopedApiFetch(): typeof apiFetch {
  const session = captureApiSession()
  return <T = any>(url: string, options: RequestInit = {}) => apiFetch<T>(url, options, session)
}
