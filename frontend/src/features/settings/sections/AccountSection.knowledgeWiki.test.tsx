import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '../../../ui'
import { useAuthStore } from '../../../stores/authStore'
import { useLocaleStore } from '../../../i18n'
import { AccountSection } from './AccountSection'

vi.mock('../../../app/useSourceCodeUrl', () => ({
  usePublicConfig: () => ({ data: { email_enabled: false } }),
}))

let host: HTMLDivElement
let root: Root
let client: QueryClient

function jsonResponse(body: unknown) {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  useLocaleStore.getState().setLocale('zh-CN')
  useAuthStore.setState({
    user: {
      id: 1,
      username: 'alice',
      email: 'alice@example.com',
      is_admin: false,
      email_verified: true,
      pending_email: null,
      created_at: null,
      last_login_at: null,
    } as never,
    isAuthenticated: true,
  })
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  client.clear()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

it('posts kind=knowledge_wiki when exporting the knowledge wiki', async () => {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if (url === '/api/account/export' && init?.method === 'POST') {
      return jsonResponse({
        id: 8,
        status: 'pending',
        size_bytes: null,
        error: null,
        created_at: '2026-01-01T00:00:00Z',
        finished_at: null,
        expires_at: null,
      })
    }
    if (url === '/api/account/export') return jsonResponse([])
    return jsonResponse({})
  })
  vi.stubGlobal('fetch', fetchMock)

  await act(async () => {
    root.render(
      <QueryClientProvider client={client}>
        <TooltipProvider>
          <MemoryRouter>
            <AccountSection />
          </MemoryRouter>
        </TooltipProvider>
      </QueryClientProvider>,
    )
  })

  const button = Array.from(host.querySelectorAll('button'))
    .find(item => item.textContent?.trim() === '导出知识 Wiki')
  expect(button).toBeTruthy()

  await act(async () => {
    button!.click()
  })

  await vi.waitFor(() => {
    const post = fetchMock.mock.calls.find(
      ([url, init]) => String(url) === '/api/account/export' && (init as RequestInit | undefined)?.method === 'POST',
    )
    expect(post).toBeTruthy()
  })

  const postCall = fetchMock.mock.calls.find(
    ([url, init]) => String(url) === '/api/account/export' && (init as RequestInit | undefined)?.method === 'POST',
  )!
  expect(JSON.parse(String((postCall[1] as RequestInit).body))).toEqual({ kind: 'knowledge_wiki' })
})
