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
