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

vi.mock('../../services/goalApi', () => ({
  getGoalTask: async (id: number) => ({ id, title: '章节任务', status: 'pending', task_type: 'learn' }),
  listDailyTasks: async () => [{ id: 47, title: '今日练习', status: 'pending', task_type: 'practice' }],
}))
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
async function render(route = '/pomodoro') {
  await act(async () => root.render(<QueryClientProvider client={client}><MemoryRouter initialEntries={[route]}><TooltipProvider><FocusPage /></TooltipProvider></MemoryRouter></QueryClientProvider>))
}
it('offers a visible daily/weekly/monthly statistics entry on the timer page', async () => {
  await render()
  const openStats = [...host.querySelectorAll('button')]
    .find(button => button.textContent?.includes('查看每日／每周／每月学习汇总'))
  expect(openStats).toBeTruthy()
  await act(async () => { openStats!.click() })
  expect(host.textContent).toContain('学习时长统计')
  expect(host.textContent).toContain('返回番茄钟')
})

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
it('restarts an unfinished task from history using its planned minutes and linked task ID', async () => {
  const start = vi.fn()
  usePomodoroStore.setState({ startTimer: start, records: [{
    id: 'r-40', taskName: '未完成练习', duration: 18, plannedDuration: 40,
    taskId: 47, completed: false, completedAt: new Date().toISOString(), date: new Date().toLocaleDateString('en-CA'),
  }] })
  // Date format in records uses the local day. Override the fixture date explicitly.
  usePomodoroStore.setState(state => ({ records: state.records.map(r => ({ ...r, date: `${new Date().getFullYear()}-${String(new Date().getMonth() + 1).padStart(2, '0')}-${String(new Date().getDate()).padStart(2, '0')}` })) }))
  await render()
  expect(host.textContent).toContain('未完成练习')
  await act(async () => { [...host.querySelectorAll('button')].find(b => b.textContent?.includes('继续此任务'))?.click() })
  expect(start).toHaveBeenLastCalledWith('未完成练习', 40, 47, null)
})

it('cancels a timer opened by mistake without asking for a stop reason', async () => {
  const cancelAccidentalStart = vi.fn(() => true)
  usePomodoroStore.setState({ isRunning: true, timerMode: 'focus', currentTask: '点错的任务', remainingTime: 1_490, duration: 25, cancelAccidentalStart })
  await render()
  const stopButton = [...host.querySelectorAll('button')].find(b => b.textContent?.trim() === '结束')
  expect(stopButton).toBeTruthy()
  await act(async () => { stopButton!.click() })
  expect(cancelAccidentalStart).toHaveBeenCalledOnce()
  expect(host.textContent).not.toContain('这一轮为什么停下')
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

it('starts the URL task and daily task with their real task IDs', async () => {
  const start = vi.fn()
  usePomodoroStore.setState({ startTimer: start })
  await render('/pomodoro?task_id=42')
  await vi.waitFor(async () => {
    await act(async () => { await Promise.resolve() })
    expect(host.textContent).toContain('关联任务：章节任务')
    expect(host.textContent).toContain('今日练习')
  })
  const button = Array.from(host.querySelectorAll('button')).find(b => b.textContent?.includes('开始专注'))!
  await act(async () => button.click())
  expect(start).toHaveBeenLastCalledWith('章节任务', 25, 42, null)
  const daily = Array.from(host.querySelectorAll('button')).find(b => b.textContent === '今日练习')!
  await act(async () => daily.click())
  expect(start).toHaveBeenLastCalledWith('今日练习', 25, 47, null)
})

async function clickFocusButton(label: string) {
  const button = Array.from(host.querySelectorAll('button')).find(b => b.textContent?.trim() === label)
  if (!button) throw new Error(`Missing focus button: ${label}`)
  await act(async () => button.click())
}

async function enterCustomMinutes(value: string) {
  const input = host.querySelector<HTMLInputElement>('#focus-custom-minutes')
  if (!input) throw new Error('Custom minutes input not open')
  await act(async () => {
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
    setter.call(input, value)
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
}

it('sets a custom duration before starting a new focus timer, without editing an existing task', async () => {
  const start = vi.fn()
  usePomodoroStore.setState({ startTimer: start })
  await render()
  await clickFocusButton('自定义')
  const startButton = Array.from(host.querySelectorAll('button')).find(b => b.textContent?.includes('开始专注')) as HTMLButtonElement
  expect(startButton.disabled).toBe(true)
  expect(start).not.toHaveBeenCalled()
  await enterCustomMinutes('20')
  await clickFocusButton('应用')
  expect(host.textContent).toContain('20:00')
  expect(startButton.disabled).toBe(false)
  await act(async () => startButton.click())
  expect(start).toHaveBeenLastCalledWith('专注学习', 20, undefined, null)
})

it.each(['0', '121', '2.5', ''])('rejects invalid custom duration %j without silently clamping', async value => {
  const start = vi.fn()
  usePomodoroStore.setState({ startTimer: start })
  await render()
  await clickFocusButton('自定义')
  await enterCustomMinutes(value)
  await clickFocusButton('应用')
  expect(host.querySelector('[role="alert"]')?.textContent).toContain('1～120')
  expect(host.querySelector<HTMLInputElement>('#focus-custom-minutes')).not.toBeNull()
  expect(host.textContent).toContain('25:00')
  expect(start).not.toHaveBeenCalled()
})

it('allows switching back from an open custom editor to a preset duration', async () => {
  const start = vi.fn()
  usePomodoroStore.setState({ startTimer: start })
  await render()
  await clickFocusButton('自定义')
  await enterCustomMinutes('35')
  await clickFocusButton('45 分钟')
  expect(host.querySelector('#focus-custom-minutes')).toBeNull()
  expect(host.textContent).toContain('45:00')
  await clickFocusButton('开始专注')
  expect(start).toHaveBeenLastCalledWith('专注学习', 45, undefined, null)
})
