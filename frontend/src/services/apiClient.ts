import { notify } from './notify'
import { captureApiSession, invalidateApiSession, type ApiSessionScope } from './sessionScope'
import { localeTag, tr } from '../i18n'

const TOKEN_KEY = 'study_assistant_token'
const CJK_MESSAGE = /[\u3400-\u9fff]/

const FRIENDLY_ERROR_CODES: Record<string, { zh: string; en: string }> = {
  agent_job_not_found: { zh: '任务记录不存在或已过期。', en: 'The task was not found or has expired.' },
  prepared_job_id_not_allowed: { zh: '当前操作不支持指定预备任务编号。', en: 'A prepared job ID is not allowed for this action.' },
  agent_job_not_resumable: { zh: '该任务当前状态无法恢复，请重新发起。', en: 'This task cannot be resumed in its current state.' },
  agent_job_still_active: { zh: '该任务仍在执行中，请稍候。', en: 'This task is still running. Please wait a moment.' },
  conflicting_kernel_job_ids: { zh: '提交的任务编号冲突，请刷新后重试。', en: 'Conflicting task IDs were provided. Refresh and try again.' },
  agent_job_not_runnable: { zh: '该任务已完成或无法再次运行。', en: 'This task has already finished or cannot be run.' },
  agent_job_not_pending: { zh: '该任务已开始处理，无需重复启动。', en: 'This task is already being processed.' },
  agent_job_not_streamable: { zh: '该任务当前不支持实时流式查看。', en: 'Live streaming is not available for this task.' },
  agent_job_not_cancellable: { zh: '该任务已结束，无法取消。', en: 'This task has already ended and cannot be cancelled.' },
  agent_execution_failed: { zh: '后台任务执行失败，请稍后重试。', en: 'The background task failed. Please try again later.' },
}

function localizeSystemError(message: string, status?: number): string {
  const mapped = FRIENDLY_ERROR_CODES[message.trim()]
  if (mapped) return localeTag() === 'en-US' ? mapped.en : mapped.zh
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

const HTML_ERROR_BODY = /^\s*<(?:!doctype|html|head|body|title|h1|center|div|p)\b/i

function summarizeHtmlError(errorText: string, status?: number): string {
  const title = errorText.match(/<title[^>]*>([^<]+)<\/title>/i)?.[1]?.trim()
  const code = status ?? Number(title?.match(/\b(50[0-9]|4\d{2})\b/)?.[1] || 0)
  if (code === 502) return '网关响应异常，请稍后重试'
  if (code === 503) return '服务暂时不可用，请稍后重试'
  if (code === 504) return '服务响应超时，请稍后重试'
  if (code >= 500) return '服务器暂时不可用，请稍后重试'
  if (title) return title.slice(0, 120)
  return status ? `HTTP ${status}` : '请求失败，请稍后重试'
}

function parseErrorBody(errorText: string, status?: number): { message?: string; code?: string; detail?: unknown } {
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
    if (HTML_ERROR_BODY.test(errorText)) {
      return { message: summarizeHtmlError(errorText, status) }
    }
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

export interface ApiFetchOptions extends RequestInit {
  /** Do not show a session-expired toast or change navigation for public probes. */
  authRedirect?: boolean
  /** The caller owns network and server error feedback. */
  quiet?: boolean
  /** This endpoint may use structured model errors as well as application errors. */
  providerErrors?: boolean
  /** Abort the request if it does not finish within this duration (ms). */
  timeoutMs?: number
}

export function isProviderUnauthorized(detail: unknown): boolean {
  if (!detail || typeof detail !== 'object') return false
  const { code, upstream_status } = detail as { code?: string; upstream_status?: number }
  return upstream_status === 401 || upstream_status === 403
    || (typeof code === 'string' && /^(ai_)?(provider_(unauthorized|auth|forbidden|authentication|auth_failed)|invalid_(api_)?key|authentication_error)$/i.test(code))
}

async function processApiResult<T>(params: {
  status: number
  errorText: string
  session: ApiSessionScope
  authRedirect: boolean
  quiet: boolean
  providerErrors: boolean
  readSuccess: () => Promise<T>
}): Promise<T> {
  const { status, errorText, session, authRedirect, quiet, providerErrors, readSuccess } = params
  const publicRoute = ['/login', '/privacy', '/reset-password', '/verify-email'].some(
    path => window.location.pathname === path
  )
  const parsed = parseErrorBody(errorText, status)
  session.assertActive()
  // A first-time guest (or a deliberate /me probe) has never had a known
  // authenticated identity in this tab. Use AuthGate's client-side navigate;
  // never flash 'session expired' or cause a full-page reload.
  if (status === 401 && authRedirect && session.userId !== null && !publicRoute
    && !(providerErrors && isProviderUnauthorized(parsed.detail))) {
    invalidateApiSession()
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

  if (status < 200 || status >= 300) {
    if (parsed.code === 'SESSION_USER_MISMATCH') invalidateApiSession()
    const error = new ApiRequestError(parsed.message || `HTTP ${status}`, {
      status,
      code: parsed.code,
      detail: parsed.detail,
      body: errorText,
    })
    if (!quiet && status >= 500) {
      notify.error(`${error.message || '服务器错误'} (${status})`)
    }
    if (status === 402 && parsed.code === 'AI_BUDGET_EXCEEDED') {
      window.dispatchEvent(new CustomEvent('mnemox:ai-budget-exceeded', {
        detail: parsed.detail,
      }))
    }
    throw error
  }

  const result = status === 204 ? undefined : await readSuccess()
  session.assertActive()
  return result as T
}

// ── GET batching ──
// First paint pages fan out to many independent JSON reads. Queue plain GETs
// for a few milliseconds and execute them in one authenticated batch request;
// every item still goes through the original backend route and error handling.

const BATCH_PATH = '/api/_batch'
const BATCH_MAX_ITEMS = 30
const BATCH_WINDOW_MS = 20
const BATCH_OPTION_KEYS = new Set(['method', 'authRedirect', 'quiet', 'providerErrors'])

interface BatchWaiter {
  resolve: (value: any) => void
  reject: (reason?: unknown) => void
}

interface BatchQueueItem {
  url: string
  authRedirect: boolean
  quiet: boolean
  providerErrors: boolean
  session: ApiSessionScope
  headers: Headers
  waiters: BatchWaiter[]
}

let _batchEnabled = import.meta.env.MODE !== 'test'
let _batchWindowMs = BATCH_WINDOW_MS
const _batchQueue: BatchQueueItem[] = []
let _batchTimer: ReturnType<typeof setTimeout> | null = null

/** Test hook: production enables batching automatically outside vitest. */
export function setApiBatchForTests(enabled: boolean): void {
  _batchEnabled = enabled
  _batchWindowMs = 0
}

function canBatchRequest(url: string, options: ApiFetchOptions, session: ApiSessionScope): boolean {
  if (!_batchEnabled || session.userId === null) return false
  if (typeof url !== 'string' || !/^\/api\/(?!(?:_batch|mcp)(?:\/|$|\?))/.test(url)) return false
  if (url.includes('#') || /\/(?:events|stream|download)(?:\/|$|\?)/.test(url)) return false
  if (Object.keys(options).some(key => !BATCH_OPTION_KEYS.has(key))) return false
  return (options.method || 'GET').toUpperCase() === 'GET'
}

function enqueueBatch<T>(
  url: string,
  options: { authRedirect: boolean; quiet: boolean; providerErrors: boolean },
  session: ApiSessionScope,
  headers: Headers,
): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const existing = _batchQueue.find(item =>
      item.url === url
      && item.authRedirect === options.authRedirect
      && item.quiet === options.quiet
      && item.providerErrors === options.providerErrors
      && item.session.signal === session.signal,
    )
    if (existing) {
      existing.waiters.push({ resolve, reject })
      return
    }
    _batchQueue.push({ url, ...options, session, headers, waiters: [{ resolve, reject }] })
    if (_batchTimer !== null) return
    _batchTimer = setTimeout(() => {
      _batchTimer = null
      const items = _batchQueue.splice(0, _batchQueue.length)
      for (let index = 0; index < items.length; index += BATCH_MAX_ITEMS) {
        const chunk = items.slice(index, index + BATCH_MAX_ITEMS)
        void sendBatchChunk(chunk).catch(err => {
          for (const item of chunk) {
            for (const waiter of item.waiters) waiter.reject(err)
          }
        })
      }
    }, _batchWindowMs)
  })
}

function settleBatchItem(
  item: BatchQueueItem,
  result: { status: number; jsonPresent?: boolean; json?: unknown; bodyText?: string },
): void {
  const { status } = result
  const jsonPresent = Boolean(result.jsonPresent)
  const decodedText = jsonPresent ? JSON.stringify(result.json) : (result.bodyText ?? '')
  const errorText = status >= 400 ? decodedText : ''
  const readSuccess = async () => {
    if (status === 204) return undefined as any
    if (jsonPresent) return result.json as any
    return JSON.parse(decodedText)
  }
  void processApiResult({
    status,
    errorText,
    session: item.session,
    authRedirect: item.authRedirect,
    quiet: item.quiet,
    providerErrors: item.providerErrors,
    readSuccess,
  }).then(
    value => { for (const waiter of item.waiters) waiter.resolve(value) },
    error => { for (const waiter of item.waiters) waiter.reject(error) },
  )
}

function rejectBatchTransport(items: BatchQueueItem[], err: unknown): void {
  if (err instanceof TypeError) {
    _networkOnline = false
    const now = Date.now()
    if (items.some(item => !item.quiet) && now - _lastNetworkToastAt > 5000) {
      _lastNetworkToastAt = now
      notify.error('暂时连不上服务器，请稍后重试')
    }
    const networkError = new ApiRequestError('暂时连不上服务器，请稍后重试', {
      code: 'NETWORK_ERROR',
      detail: err.message,
    })
    for (const item of items) {
      for (const waiter of item.waiters) waiter.reject(networkError)
    }
    return
  }
  for (const item of items) {
    for (const waiter of item.waiters) waiter.reject(err)
  }
}

async function sendBatchChunk(items: BatchQueueItem[]): Promise<void> {
  const first = items[0]
  const batchHeaders = new Headers(first.headers)
  batchHeaders.delete('Accept')
  batchHeaders.set('Content-Type', 'application/json')
  let res: Response
  try {
    res = await fetch(BATCH_PATH, {
      method: 'POST',
      headers: batchHeaders,
      body: JSON.stringify({ requests: items.map(item => item.url) }),
      credentials: 'same-origin',
      redirect: 'follow',
    })
    _networkOnline = true
  } catch (err) {
    rejectBatchTransport(items, err)
    return
  }

  if (!res.ok) {
    const errorText = await res.text()
    for (const item of items) {
      settleBatchItem(item, { status: res.status, bodyText: errorText })
    }
    return
  }

  let payload: { results?: Array<{ status: number; json?: unknown; text?: string }> }
  try {
    payload = await res.json()
  } catch {
    const error = new ApiRequestError('批量接口响应格式异常', { status: 502, code: 'BATCH_BAD_RESPONSE' })
    for (const item of items) {
      for (const waiter of item.waiters) waiter.reject(error)
    }
    return
  }
  const results = payload?.results
  if (!Array.isArray(results) || results.length !== items.length) {
    const error = new ApiRequestError('批量接口返回条目不匹配', { status: 502, code: 'BATCH_BAD_RESPONSE' })
    for (const item of items) {
      for (const waiter of item.waiters) waiter.reject(error)
    }
    return
  }
  items.forEach((item, index) => {
    const result = results[index] || { status: 502, text: '批量接口缺少条目' }
    settleBatchItem(item, {
      status: result.status,
      jsonPresent: Object.prototype.hasOwnProperty.call(result, 'json'),
      json: result.json,
      bodyText: typeof result.text === 'string' ? result.text : '',
    })
  })
}

export async function apiFetch<T = any>(
  url: string,
  options: ApiFetchOptions = {},
  session: ApiSessionScope = captureApiSession(),
): Promise<T> {
  session.assertActive()
  const { authRedirect = true, quiet = false, providerErrors = false, timeoutMs, ...fetchOptions } = options
  const headers = new Headers(fetchOptions.headers || {})
  headers.set('Accept-Language', localeTag())
  headers.set('X-Mnemox-Locale', localeTag())
  headers.set('X-Mnemox-Time-Zone', Intl.DateTimeFormat().resolvedOptions().timeZone)
  if (session.userId !== null) headers.set('X-Mnemox-User-Id', String(session.userId))

  if (canBatchRequest(url, options, session)) {
    return enqueueBatch<T>(url, { authRedirect, quiet, providerErrors }, session, headers)
  }

  let timedOut = false
  let timeoutId: ReturnType<typeof setTimeout> | null = null
  const timeoutController = timeoutMs && timeoutMs > 0 ? new AbortController() : null
  if (timeoutController && timeoutMs) {
    timeoutId = setTimeout(() => {
      timedOut = true
      timeoutController.abort()
    }, timeoutMs)
  }

  const signals: AbortSignal[] = [session.signal]
  if (fetchOptions.signal) signals.push(fetchOptions.signal)
  if (timeoutController) signals.push(timeoutController.signal)
  const signal = signals.length === 1 ? signals[0] : AbortSignal.any(signals)

  // Set Content-Type for non-FormData requests
  if (fetchOptions.body && !(fetchOptions.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }

  let res: Response
  try {
    // Keep the fetch redirect behavior explicit while the browser attaches
    // the same-origin HttpOnly session cookie automatically.
    res = await fetch(url, { ...fetchOptions, signal, headers, redirect: 'follow', credentials: 'same-origin' })
    session.assertActive()
  } catch (err) {
    if (timedOut) {
      throw new ApiRequestError('请求超时，请稍后重试', { code: 'TIMEOUT' })
    }
    // TypeError from fetch usually means network failure
    if (err instanceof TypeError) {
      _networkOnline = false
      const now = Date.now()
      if (!quiet && now - _lastNetworkToastAt > 5000) {
        _lastNetworkToastAt = now
        notify.error('暂时连不上服务器，请稍后重试')
      }
      throw new ApiRequestError('暂时连不上服务器，请稍后重试', {
        code: 'NETWORK_ERROR',
        detail: err.message,
      })
    }
    throw err
  } finally {
    if (timeoutId !== null) clearTimeout(timeoutId)
  }

  // Successful fetch means network is reachable
  _networkOnline = true

  const errorText = res.ok ? '' : await res.text()
  return processApiResult<T>({
    status: res.status,
    errorText,
    session,
    authRedirect,
    quiet,
    providerErrors,
    readSuccess: () => res.json(),
  })
}

/** Capture before any local I/O, so a delayed operation cannot use a new login. */
export function scopedApiFetch(): typeof apiFetch {
  const session = captureApiSession()
  return <T = any>(url: string, options: RequestInit = {}) => apiFetch<T>(url, options, session)
}

/** Download an authenticated text/markdown file attachment (e.g. SKILL.md) via browser save. */
export async function apiDownloadTextFile(
  url: string,
  fallbackFilename: string,
): Promise<string> {
  const session = captureApiSession()
  session.assertActive()
  const headers = new Headers()
  headers.set('Accept-Language', localeTag())
  headers.set('X-Mnemox-Locale', localeTag())
  headers.set('X-Mnemox-Time-Zone', Intl.DateTimeFormat().resolvedOptions().timeZone)
  if (session.userId !== null) headers.set('X-Mnemox-User-Id', String(session.userId))

  const res = await fetch(url, {
    method: 'GET',
    headers,
    signal: session.signal,
    redirect: 'follow',
    credentials: 'same-origin',
  })
  session.assertActive()
  if (!res.ok) {
    const errorText = await res.text()
    const parsed = parseErrorBody(errorText, res.status)
    throw new ApiRequestError(parsed.message || `HTTP ${res.status}`, {
      status: res.status,
      code: parsed.code,
      detail: parsed.detail,
      body: errorText,
    })
  }
  const text = await res.text()
  const disposition = res.headers.get('Content-Disposition') || ''
  const match = disposition.match(/filename="?([^";\n]+)"?/i)
  const filename = (match?.[1] || fallbackFilename).trim() || fallbackFilename
  const blob = new Blob([text], { type: 'text/markdown;charset=utf-8' })
  const blobUrl = URL.createObjectURL(blob)
  try {
    const link = document.createElement('a')
    link.href = blobUrl
    link.download = filename
    document.body.appendChild(link)
    link.click()
    link.remove()
  } finally {
    setTimeout(() => URL.revokeObjectURL(blobUrl), 1000)
  }
  return filename
}
