import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { apiFetch, getApiErrorMessage, loginUrlFor, setApiBatchForTests } from './apiClient'
import { getMe } from './authApi'
import { setApiSessionUser, SESSION_INVALIDATED_EVENT } from './sessionScope'
import { setNotifySink } from './notify'
import { useLocaleStore } from '../i18n'
import { getDashboard } from './learningApi'
import { getAllProviders, retryRetrievalProjection } from './aiSettingsApi'
import { startPomodoro } from './pomodoroApi'
import { listConversations } from './conversationApi'
import { listGoals } from './goalApi'
import { draftAgentWrite } from './agentApi'
import { getCurrentQuote } from './motivationApi'
import { listReviewTasks } from './reviewApi'

function mockFetchResponse(status: number, body: unknown) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () =>
      new Response(JSON.stringify(body), {
        status,
        headers: { 'Content-Type': 'application/json' },
      }),
    ),
  )
}

describe('apiFetch GET batching', () => {
  beforeEach(() => {
    setApiSessionUser(13)
    setApiBatchForTests(true)
    setNotifySink(null)
    window.history.replaceState(null, '', '/')
    useLocaleStore.getState().setLocale('zh-CN')
  })

  afterEach(() => {
    setApiBatchForTests(false)
    setApiSessionUser(null)
  })

  it('coalesces concurrent plain GETs into one authenticated batch request', async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) =>
      new Response(JSON.stringify({
        results: [
          { status: 200, json: { first: 1 } },
          { status: 200, json: { second: 2 } },
        ],
      }), { status: 200, headers: { 'Content-Type': 'application/json' } }),
    )
    vi.stubGlobal('fetch', fetchMock)

    const [first, second] = await Promise.all([
      apiFetch<{ first: number }>('/api/one?x=1'),
      apiFetch<{ second: number }>('/api/two'),
    ])

    expect(first).toEqual({ first: 1 })
    expect(second).toEqual({ second: 2 })
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(fetchMock.mock.calls[0][0]).toBe('/api/_batch')
    const init = fetchMock.mock.calls[0][1] as RequestInit
    expect(init.method).toBe('POST')
    expect(JSON.parse(String(init.body))).toEqual({ requests: ['/api/one?x=1', '/api/two'] })
  })

  it('coalesces duplicate GETs already queued in the same batch window', async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) =>
      new Response(JSON.stringify({
        results: [{ status: 200, json: { preferences: true } }],
      }), { status: 200, headers: { 'Content-Type': 'application/json' } }),
    )
    vi.stubGlobal('fetch', fetchMock)

    const [first, second] = await Promise.all([
      apiFetch<{ preferences: boolean }>('/api/coach/preferences'),
      apiFetch<{ preferences: boolean }>('/api/coach/preferences'),
    ])

    expect(first).toEqual({ preferences: true })
    expect(second).toEqual({ preferences: true })
    expect(fetchMock).toHaveBeenCalledTimes(1)
    const init = fetchMock.mock.calls[0][1] as RequestInit
    expect(JSON.parse(String(init.body))).toEqual({ requests: ['/api/coach/preferences'] })
  })

  it('surfaces per-item errors with their original status and detail', async () => {
    vi.stubGlobal('fetch', vi.fn(async () =>
      new Response(JSON.stringify({
        results: [{ status: 400, json: { detail: { code: 'BAD_INPUT', message: '参数不对' } } }],
      }), { status: 200, headers: { 'Content-Type': 'application/json' } }),
    ))

    await expect(apiFetch('/api/one')).rejects.toMatchObject({
      status: 400,
      code: 'BAD_INPUT',
      message: '参数不对',
    })
  })

  it('keeps excluded routes on the direct transport', async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) =>
      new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await expect(apiFetch('/api/mcp')).resolves.toEqual({ ok: true })
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(fetchMock.mock.calls[0][0]).toBe('/api/mcp')
  })
})

describe('apiFetch error handling', () => {
  beforeEach(() => {
    setApiSessionUser(null)
    setNotifySink(null)
    window.history.replaceState(null, '', '/')
    localStorage.clear()
    useLocaleStore.getState().setLocale('zh-CN')
    vi.restoreAllMocks()
  })

  it('does not show expired session or reload for a first-time guest', async () => {
    const notifications = vi.fn()
    setNotifySink(notifications)
    mockFetchResponse(401, { detail: '未提供访问令牌' })
    const result = await getMe()
    expect(result).toBeNull()
    expect(window.location.pathname).toBe('/')
    expect(notifications).not.toHaveBeenCalled()
    expect(fetch).toHaveBeenCalledWith(
      '/api/auth/me',
      expect.objectContaining({ credentials: 'same-origin' }),
    )
  })

  it('public pages never show session expired even for a stale known session', async () => {
    const notifications = vi.fn()
    setNotifySink(notifications)
    setApiSessionUser(13)
    window.history.replaceState(null, '', '/privacy')
    mockFetchResponse(401, { detail: '登录状态已失效' })
    await expect(apiFetch('/api/private')).rejects.toMatchObject({ status: 401 })
    expect(notifications).not.toHaveBeenCalled()
    expect(window.location.pathname).toBe('/privacy')
    setApiSessionUser(null)
  })

  it('invalidates the active API session on an authenticated 401 response', async () => {
    const notifications = vi.fn()
    const invalidated = vi.fn()
    setNotifySink(notifications)
    setApiSessionUser(13)
    window.history.replaceState(null, '', '/notes')
    window.addEventListener(SESSION_INVALIDATED_EVENT, invalidated)
    mockFetchResponse(401, { detail: '登录状态已失效' })
    try {
      await expect(apiFetch('/api/private')).rejects.toMatchObject({ status: 401 })
      expect(invalidated).toHaveBeenCalledOnce()
    } finally {
      window.removeEventListener(SESSION_INVALIDATED_EVENT, invalidated)
      setApiSessionUser(null)
    }
  })

  it('dispatches a global event for an AI budget 402 so the learner can consent', async () => {
    setApiSessionUser(13)
    const listener = vi.fn()
    window.addEventListener('mnemox:ai-budget-exceeded', listener)
    const budget = { period: '2026-12', used_tokens: 1200, monthly_token_limit: 1000 }
    mockFetchResponse(402, {
      detail: { code: 'AI_BUDGET_EXCEEDED', message: '本月预算已用完', budget },
    })
    try {
      await expect(apiFetch('/api/ai-budget')).rejects.toMatchObject({
        status: 402,
        code: 'AI_BUDGET_EXCEEDED',
      })
      expect(listener).toHaveBeenCalledOnce()
      expect((listener.mock.calls[0][0] as CustomEvent).detail).toEqual({
        code: 'AI_BUDGET_EXCEEDED',
        message: '本月预算已用完',
        budget,
      })
    } finally {
      window.removeEventListener('mnemox:ai-budget-exceeded', listener)
      setApiSessionUser(null)
    }
  })

  it('throws a readable API error parsed from detail.message', async () => {
    mockFetchResponse(400, {
      detail: {
        code: 'AI_PROVIDER_NOT_CONFIGURED',
        message: 'AI 提供商未配置',
      },
    })

    await expect(apiFetch('/api/fail')).rejects.toMatchObject({
      status: 400,
      code: 'AI_PROVIDER_NOT_CONFIGURED',
      message: 'AI 提供商未配置',
    })
  })

  it('lets service APIs propagate failures instead of returning null', async () => {
    mockFetchResponse(500, { detail: '学习数据加载失败' })

    await expect(getDashboard()).rejects.toMatchObject({
      status: 500,
      message: '学习数据加载失败',
    })
  })

  it('does not turn AI settings failures into empty data', async () => {
    mockFetchResponse(503, { detail: 'AI 设置服务不可用' })

    await expect(getAllProviders()).rejects.toMatchObject({
      status: 503,
      message: 'AI 设置服务不可用',
    })
  })

  it('retries retrieval projections through the authenticated POST endpoint', async () => {
    mockFetchResponse(200, {
      source_type: 'material',
      source_id: 17,
      backend: 'chroma',
      status: 'ready',
      operation: 'retry',
      source_version: 2,
      chunk_count: 3,
      vector_chunk_count: 3,
      attempt_count: 2,
    })

    const projection = await retryRetrievalProjection(17)

    expect(projection.status).toBe('ready')
    expect(projection.attempt_count).toBe(2)
    expect(fetch).toHaveBeenCalledWith(
      '/api/rag/projections/17/retry',
      expect.objectContaining({ method: 'POST' }),
    )
  })

  it('propagates retrieval projection retry failures to the material sidebar', async () => {
    mockFetchResponse(404, { detail: '检索投影不存在' })

    await expect(retryRetrievalProjection(17)).rejects.toMatchObject({
      status: 404,
      message: '检索投影不存在',
    })
  })

  it('does not turn pomodoro failures into null', async () => {
    mockFetchResponse(500, { detail: '番茄钟服务失败' })

    await expect(startPomodoro('专注学习', 25)).rejects.toMatchObject({
      status: 500,
      message: '番茄钟服务失败',
    })
  })

  it('does not turn conversation list failures into an empty list', async () => {
    mockFetchResponse(503, { detail: '对话服务不可用' })

    await expect(listConversations()).rejects.toMatchObject({
      status: 503,
      message: '对话服务不可用',
    })
  })

  it('does not turn goal list failures into an empty list', async () => {
    mockFetchResponse(500, { detail: '目标服务失败' })

    await expect(listGoals()).rejects.toMatchObject({
      status: 500,
      message: '目标服务失败',
    })
  })

  it('does not turn agent draft failures into null', async () => {
    mockFetchResponse(503, { detail: 'Agent 服务不可用' })

    await expect(draftAgentWrite('帮我写个计划')).rejects.toMatchObject({
      status: 503,
      message: 'Agent 服务不可用',
    })
  })

  it('does not turn motivation current quote failures into null', async () => {
    mockFetchResponse(500, { detail: '激励语录服务失败' })

    await expect(getCurrentQuote()).rejects.toMatchObject({
      status: 500,
      message: '激励语录服务失败',
    })
  })

  it('does not turn review task failures into an empty list', async () => {
    mockFetchResponse(500, { detail: '复习服务失败' })

    await expect(listReviewTasks()).rejects.toMatchObject({
      status: 500,
      message: '复习服务失败',
    })
  })

  it('localizes Chinese backend system errors without translating response data', async () => {
    useLocaleStore.getState().setLocale('en-US')
    // Escapes prevent the UI transform from translating the simulated raw server payload.
    const rawDetail = String.fromCodePoint(0x8d44, 0x6599, 0x4e0d, 0x5b58, 0x5728)
    mockFetchResponse(404, { detail: rawDetail })

    await expect(apiFetch('/api/materials/404')).rejects.toMatchObject({
      status: 404,
      message: 'Material not found.',
      detail: rawDetail,
    })
  })

  it('formats unknown errors with a fallback message', () => {
    expect(getApiErrorMessage(null, '加载失败')).toBe('加载失败')
  })

  it('wraps network failures with a readable API error', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => {
      throw new TypeError('Failed to fetch')
    }))

    await expect(apiFetch('/api/fail')).rejects.toMatchObject({
      code: 'NETWORK_ERROR',
      message: '暂时连不上服务器，请稍后重试',
    })
  })

  it('summarizes HTML gateway 502 error pages cleanly instead of exposing raw HTML', async () => {
    const notifications = vi.fn()
    setNotifySink(notifications)
    const nginxHtml = '<html><head><title>502 Bad Gateway</title></head><body><center><h1>502 Bad Gateway</h1></center><hr><center>nginx</center></body></html><!-- a padding to disable MSIE and Chrome friendly error page -->'
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(nginxHtml, { status: 502, headers: { 'Content-Type': 'text/html' } })),
    )

    await expect(apiFetch('/api/dashboard')).rejects.toMatchObject({
      status: 502,
      message: '网关响应异常，请稍后重试',
    })
    expect(notifications).toHaveBeenCalledWith('error', '网关响应异常，请稍后重试 (502)')
    expect(getApiErrorMessage(nginxHtml, '加载失败')).toBe('网关响应异常，请稍后重试')
  })
})

describe('loginUrlFor', () => {
  it('sends a lost session to the login page and remembers the page to come back to', () => {
    expect(loginUrlFor({ pathname: '/oauth/consent', search: '?request=abc' })).toBe('/login?next=%2Foauth%2Fconsent%3Frequest%3Dabc')
    expect(loginUrlFor({ pathname: '/conversations/7', search: '' })).toBe('/login?next=%2Fconversations%2F7')
    expect(loginUrlFor({ pathname: '/', search: '' })).toBe('/login')
  })
})
