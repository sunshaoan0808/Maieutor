import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { FocusPage } from './FocusPage'
import { TooltipProvider } from '../../ui'
import { useAuthStore } from '../../stores/authStore'
import { usePomodoroStore } from '../../stores/pomodoroStore'
import type { UserInfo } from '../../services/authApi'

vi.mock('../../services/motivationApi', () => ({ getCurrentQuote: async () => null }))
let root: Root
let host: HTMLDivElement
let client: QueryClient
const task = (title: string) => ({ id: title, title, minutes: 25, setId: 'default', color: 'green', completed: false, createdAt: '', updatedAt: '' })
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  localStorage.clear()
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  usePomodoroStore.setState({ records: [], lastSyncError: null, loadBackgroundImagePreference: vi.fn(async () => {}) })
  useAuthStore.setState({ user: { id: 101 } as UserInfo })
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  host = document.createElement('div'); document.body.append(host); root = createRoot(host)
})
afterEach(() => { act(() => root.unmount()); host.remove(); client.clear(); vi.unstubAllGlobals(); useAuthStore.setState({ user: null }); usePomodoroStore.setState(usePomodoroStore.getInitialState()) })
async function render() {
  await act(async () => root.render(<QueryClientProvider client={client}><MemoryRouter><TooltipProvider><FocusPage /></TooltipProvider></MemoryRouter></QueryClientProvider>))
}
it('loads separate task lists when switching accounts and leaves unowned old storage untouched', async () => {
  localStorage.setItem('mnemox_pomodoro_focus_tasks:user:101', JSON.stringify([task('账号一任务')]))
  localStorage.setItem('mnemox_pomodoro_focus_tasks:user:202', JSON.stringify([task('账号二任务')]))
  const legacy = JSON.stringify([task('未分账号的旧任务')])
  localStorage.setItem('mnemox_pomodoro_focus_tasks', legacy)
  await render()
  expect(host.textContent).toContain('账号一任务')
  expect(host.textContent).not.toContain('账号二任务')
  act(() => useAuthStore.setState({ user: { id: 202 } as UserInfo }))
  expect(host.textContent).toContain('账号二任务')
  expect(host.textContent).not.toContain('账号一任务')
  expect(host.textContent).not.toContain('未分账号的旧任务')
  expect(localStorage.getItem('mnemox_pomodoro_focus_tasks')).toBe(legacy)
  expect(localStorage.getItem('mnemox_pomodoro_focus_tasks:user:101')).toContain('账号一任务')
})
it('exposes a retry that sends pending records before refreshing history', async () => {
  const steps: string[] = []
  usePomodoroStore.setState({ lastSyncError: '连接中断',
    syncPendingRecords: vi.fn(async () => { steps.push('sync') }),
    refreshRecordsFromBackend: vi.fn(async () => { steps.push('refresh'); usePomodoroStore.setState({ lastSyncError: null }) }),
  })
  await render()
  expect(host.textContent).toContain('专注记录同步失败')
  const retry = [...host.querySelectorAll('button')].find(b => b.textContent === '重试同步')!
  await act(async () => retry.click())
  expect(steps).toEqual(['sync', 'refresh'])
  expect(host.textContent).not.toContain('专注记录同步失败')
})
