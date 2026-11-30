import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '../../../ui'
import { useAuthStore } from '../../../stores/authStore'
import { useLocaleStore } from '../../../i18n'
import { AdminSection } from './AdminSection'

const api = vi.hoisted(() => ({
  settings: vi.fn(),
  saveSettings: vi.fn(),
  users: vi.fn(),
  createUser: vi.fn(),
  changeUser: vi.fn(),
  deleteUser: vi.fn(),
  resetLink: vi.fn(),
  invites: vi.fn(),
  createInvite: vi.fn(),
  revokeInvite: vi.fn(),
  emailTest: vi.fn(),
  events: vi.fn(),
}))

vi.mock('../../../services/adminApi', () => ({ adminApi: api }))

let host: HTMLDivElement
let root: Root
let client: QueryClient

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  useLocaleStore.getState().setLocale('zh-CN')
  Object.values(api).forEach(fn => fn.mockReset())
  api.settings.mockResolvedValue({
    registration_mode: 'invite',
    registration_mode_source: 'admin',
    email_enabled: false,
    smtp_host: '',
    public_base_url_set: true,
  })
  api.invites.mockResolvedValue([
    {
      id: 11,
      note: '测试邀请',
      code_hint: 'ABCD',
      max_uses: 5,
      used_count: 1,
      expires_at: '2099-01-01T00:00:00Z',
      revoked_at: null,
      created_at: '2026-11-01T00:00:00Z',
      status: 'active',
    },
  ])
  api.users.mockResolvedValue({
    items: [
      {
        id: 2,
        username: 'bob',
        email: 'bob@example.com',
        is_admin: false,
        is_active: true,
        created_at: null,
        last_login_at: null,
      },
    ],
    total: 1,
  })
  api.events.mockResolvedValue([])
  api.revokeInvite.mockResolvedValue({})
  api.changeUser.mockResolvedValue({})
  useAuthStore.setState({ user: { id: 1, username: 'admin', is_admin: true } as never })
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

const settle = () => act(async () => { await new Promise(resolve => setTimeout(resolve, 15)) })

it('uses Confirm dialog instead of window.confirm when revoking an invite', async () => {
  const nativeConfirm = vi.spyOn(window, 'confirm').mockImplementation(() => true)
  await act(async () => {
    root.render(
      <QueryClientProvider client={client}>
        <TooltipProvider>
          <AdminSection />
        </TooltipProvider>
      </QueryClientProvider>,
    )
  })
  await settle()

  const revokeTrigger = Array.from(host.querySelectorAll('button')).find(b => b.textContent?.trim() === '撤销')!
  await act(async () => {
    revokeTrigger.click()
  })

  expect(nativeConfirm).not.toHaveBeenCalled()
  expect(api.revokeInvite).not.toHaveBeenCalled()

  const dialog = document.querySelector('[role="alertdialog"]')
  expect(dialog).not.toBeNull()
  expect(dialog?.textContent).toContain('撤销后这个邀请码就不能再用了。')

  const confirmBtn = Array.from(dialog!.querySelectorAll('button')).find(b => b.textContent?.trim() === '撤销')!
  await act(async () => {
    confirmBtn.click()
  })
  await settle()

  expect(api.revokeInvite).toHaveBeenCalledWith(11)
})
