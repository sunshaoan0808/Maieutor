import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useAuthStore } from '../../stores/authStore'
import { useLocaleStore } from '../../i18n'
import { PrivacyPage } from './PrivacyPage'

let host: HTMLDivElement
let root: Root

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  useLocaleStore.getState().setLocale('zh-CN')
  useAuthStore.setState({ isAuthenticated: false, user: null })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

it('shows loading state initially without flashing fallback error and links back to /today when authenticated', async () => {
  let resolveFetch!: (res: Response) => void
  vi.stubGlobal(
    'fetch',
    vi.fn(() => new Promise<Response>(resolve => { resolveFetch = resolve })),
  )
  useAuthStore.setState({ isAuthenticated: true })

  await act(async () => {
    root.render(
      <MemoryRouter>
        <PrivacyPage />
      </MemoryRouter>,
    )
  })

  expect(host.querySelector('[role="status"]')).not.toBeNull()
  expect(host.textContent).not.toContain('隐私说明暂时不可用')
  expect(host.querySelector('a')?.getAttribute('href')).toBe('/today')

  await act(async () => {
    resolveFetch(
      new Response('# 隐私政策\n\n您的学习数据归您所有。', {
        status: 200,
        headers: { 'content-type': 'text/markdown; charset=utf-8' },
      }),
    )
  })

  await vi.waitFor(() => {
    expect(host.textContent).toContain('隐私政策')
  }, { timeout: 5000 })
  expect(host.textContent).not.toContain('隐私说明暂时不可用')
})

it('shows fallback error only when fetch fails and links back to /login when signed out', async () => {
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')))
  useAuthStore.setState({ isAuthenticated: false })

  await act(async () => {
    root.render(
      <MemoryRouter>
        <PrivacyPage />
      </MemoryRouter>,
    )
    await new Promise(resolve => setTimeout(resolve, 20))
  })

  expect(host.querySelector('a')?.getAttribute('href')).toBe('/login')
  expect(host.querySelector('[role="alert"]')?.textContent).toContain('隐私说明暂时不可用')
})
