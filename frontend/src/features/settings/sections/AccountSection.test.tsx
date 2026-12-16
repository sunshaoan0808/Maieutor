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
vi.mock('../../../services/accountApi', () => ({
  accountApi: {
    listExports: vi.fn().mockResolvedValue([]),
    startExport: vi.fn(),
    downloadExport: vi.fn(),
    deleteAccount: vi.fn(),
  },
}))

let host: HTMLDivElement
let root: Root
let client: QueryClient
const logout = vi.fn()

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  useLocaleStore.getState().setLocale('zh-CN')
  logout.mockReset()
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
    logout,
  })
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  client.clear()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

it('uses Confirm dialog instead of window.confirm when logging out all devices', async () => {
  const nativeConfirm = vi.spyOn(window, 'confirm').mockImplementation(() => true)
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

  const trigger = Array.from(host.querySelectorAll('button')).find(b => b.textContent?.trim() === '退出所有设备')!
  await act(async () => {
    trigger.click()
  })

  expect(nativeConfirm).not.toHaveBeenCalled()
  expect(logout).not.toHaveBeenCalled()
  const dialog = document.querySelector('[role="alertdialog"]')
  expect(dialog).not.toBeNull()
  expect(dialog?.textContent).toContain('确定退出所有设备？所有设备的登录状态都会失效。')

  const confirmBtn = Array.from(dialog!.querySelectorAll('button')).find(b => b.textContent?.trim() === '退出所有设备')!
  await act(async () => {
    confirmBtn.click()
  })

  expect(logout).toHaveBeenCalledWith({ allDevices: true })
})

it('hides download button for already-expired exports and transitions automatically across expiry while open', async () => {
  const { accountApi } = await import('../../../services/accountApi')
  vi.useFakeTimers()
  try {
    const baseTime = new Date('2026-12-16T10:00:00Z')
    vi.setSystemTime(baseTime)

    const flushQuery = async () => {
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
    }

    // Case 1: Backend still sent status='ready' with expires_at in the past -> must NOT show download button.
    vi.mocked(accountApi.listExports).mockResolvedValueOnce([
      {
        id: 71,
        status: 'ready',
        size_bytes: 2 * 1024 * 1024,
        error: null,
        created_at: '2026-12-15T09:00:00Z',
        finished_at: '2026-12-15T09:01:00Z',
        expires_at: '2026-12-16T09:59:59Z',
      },
    ])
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
    await flushQuery()
    expect(host.textContent).not.toContain('下载（')
    expect(host.textContent).toContain('开始导出')
    expect(host.textContent).toContain('上次导出文件已过期，请重新导出')

    // Case 2: Valid export expires 2 seconds after opening the panel -> switches from Download to Re-export.
    await act(async () => { root.unmount() })
    root = createRoot(host)
    client.clear()
    vi.mocked(accountApi.listExports).mockResolvedValueOnce([
      {
        id: 72,
        status: 'ready',
        size_bytes: 1024 * 1024,
        error: null,
        created_at: '2026-12-16T09:59:00Z',
        finished_at: '2026-12-16T09:59:30Z',
        expires_at: new Date(baseTime.getTime() + 2000).toISOString(),
      },
    ])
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
    await flushQuery()
    expect(host.textContent).toContain('下载（1.0 MB）')

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2200)
    })
    expect(host.textContent).not.toContain('下载（')
    expect(host.textContent).toContain('开始导出')
    expect(host.textContent).toContain('上次导出文件已过期，请重新导出')

    // Case 3: Failed export continues to show failure state and Retry button.
    await act(async () => { root.unmount() })
    root = createRoot(host)
    client.clear()
    vi.mocked(accountApi.listExports).mockResolvedValueOnce([
      {
        id: 73,
        status: 'failed',
        size_bytes: null,
        error: 'RuntimeError',
        created_at: '2026-12-16T10:00:00Z',
        finished_at: '2026-12-16T10:00:01Z',
        expires_at: null,
      },
    ])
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
    await flushQuery()
    expect(host.textContent).toContain('上次导出失败')
    expect(host.textContent).toContain('重试')
  } finally {
    vi.useRealTimers()
  }
})
