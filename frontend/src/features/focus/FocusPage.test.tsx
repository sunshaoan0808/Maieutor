import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { FocusPage } from './FocusPage'
import { PomodoroTicker } from './PomodoroTicker'
import { TooltipProvider } from '../../ui'
import { useAuthStore } from '../../stores/authStore'
import { switchPomodoroAccount, usePomodoroStore } from '../../stores/pomodoroStore'
import { setApiSessionUser } from '../../services/sessionScope'
import type { UserInfo } from '../../services/authApi'

const coachMocks = vi.hoisted(() => ({ evaluateCoach: vi.fn().mockResolvedValue({}) }))
const feedbackMocks = vi.hoisted(() => ({
  prepareFocusSound: vi.fn(),
  signalFocusCompletion: vi.fn().mockResolvedValue(undefined),
}))

vi.mock('../../services/coachApi', async importOriginal => ({
  ...await importOriginal<typeof import('../../services/coachApi')>(),
  ...coachMocks,
}))
vi.mock('./focusFeedback', () => feedbackMocks)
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
  coachMocks.evaluateCoach.mockClear()
  feedbackMocks.signalFocusCompletion.mockClear()
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  usePomodoroStore.setState({ records: [], lastSyncError: null, loadBackgroundImagePreference: vi.fn(async () => {}) })
  useAuthStore.setState({ user: { id: 101 } as UserInfo })
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  host = document.createElement('div'); document.body.append(host); root = createRoot(host)
})
afterEach(() => { act(() => root.unmount()); host.remove(); client.clear(); vi.useRealTimers(); vi.unstubAllGlobals(); setApiSessionUser(null); useAuthStore.setState({ user: null }); usePomodoroStore.setState(usePomodoroStore.getInitialState()); document.querySelectorAll('[data-radix-portal]').forEach(n => n.remove()) })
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

it.each(['0', '181', '2.5', ''])('rejects invalid custom duration %j without silently clamping', async value => {
  const start = vi.fn()
  usePomodoroStore.setState({ startTimer: start })
  await render()
  await clickFocusButton('自定义')
  await enterCustomMinutes(value)
  await clickFocusButton('应用')
  expect(host.querySelector('[role="alert"]')?.textContent).toContain('1～180')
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

it('switches between inkstone dial and hourglass instruments and persists preference', async () => {
  await render()
  const dialBtn = Array.from(host.querySelectorAll('button')).find(b => b.textContent?.includes('墨砚日晷'))!
  const hgBtn = Array.from(host.querySelectorAll('button')).find(b => b.textContent?.includes('液态沙漏'))!
  expect(dialBtn.getAttribute('aria-pressed')).toBe('true')
  expect(hgBtn.getAttribute('aria-pressed')).toBe('false')
  await act(async () => hgBtn.click())
  expect(hgBtn.getAttribute('aria-pressed')).toBe('true')
  expect(localStorage.getItem('mnemox_focus_instrument')).toBe('hourglass')
})

it('prefills task from learning map focus_title query and renders today focus seals', async () => {
  const start = vi.fn()
  const today = `${new Date().getFullYear()}-${String(new Date().getMonth() + 1).padStart(2, '0')}-${String(new Date().getDate()).padStart(2, '0')}`
  usePomodoroStore.setState({
    startTimer: start,
    records: [{
      id: 'seal-1', taskName: '异步并发', duration: 25, plannedDuration: 25,
      completed: true, completedAt: new Date().toISOString(), date: today,
    }],
  })
  await render('/pomodoro?focus_title=Tool%20Calling&quick=30')
  expect(host.textContent).toContain('来自学习地图：Tool Calling')
  expect(host.textContent).toContain('30:00')
  expect(host.textContent).toContain('今日专注印记')
  expect(host.textContent).toContain('异步并发')
  await clickFocusButton('开始专注')
  expect(start).toHaveBeenLastCalledWith('Tool Calling', 30, undefined, null)
})

it('winds multiple laps on the inkstone dial past 60 min up to 180 min', async () => {
  const start = vi.fn()
  usePomodoroStore.setState({ startTimer: start })
  await render()
  const dial = host.querySelector<SVGSVGElement>('svg[data-dial-svg="true"]')!
  expect(dial).toBeTruthy()
  vi.spyOn(dial, 'getBoundingClientRect').mockReturnValue({
    left: 0, top: 0, width: 200, height: 200, right: 200, bottom: 200, x: 0, y: 0, toJSON: () => ({}),
  })
  const pt = (deg: number) => {
    const rad = ((deg - 90) * Math.PI) / 180
    return { clientX: 100 + Math.cos(rad) * 80, clientY: 100 + Math.sin(rad) * 80 }
  }
  await act(async () => {
    dial.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, pointerId: 1, pointerType: 'mouse', button: 0, ...pt(180) }))
  })
  expect(host.textContent).toContain('30:00')
  // Wind clockwise past 12 o'clock into lap 2 (30 -> 45 -> 60 -> 75 -> 90)
  for (const deg of [270, 355, 90, 180]) {
    await act(async () => {
      dial.dispatchEvent(new PointerEvent('pointermove', { bubbles: true, pointerId: 1, pointerType: 'mouse', ...pt(deg) }))
    })
  }
  expect(host.textContent).toContain('90:00')
  expect(host.textContent).toContain('第 2 圈')
  // Wind two more full laps to verify cap at 180 min
  for (let i = 0; i < 10; i++) {
    for (const deg of [270, 355, 90, 180]) {
      await act(async () => {
        dial.dispatchEvent(new PointerEvent('pointermove', { bubbles: true, pointerId: 1, pointerType: 'mouse', ...pt(deg) }))
      })
    }
  }
  await act(async () => {
    dial.dispatchEvent(new PointerEvent('pointerup', { bubbles: true, pointerId: 1, pointerType: 'mouse', ...pt(180) }))
  })
  expect(host.textContent).toContain('180:00')
  expect(host.textContent).toContain('第 3 圈')
  await clickFocusButton('开始专注')
  expect(start).toHaveBeenLastCalledWith('专注学习', 180, undefined, null)
})

it('excludes ongoing paused time when confirming stop and reporting actual_minutes to coach', async () => {
  vi.useFakeTimers()
  const t0 = Date.parse('2026-05-23T10:00:00Z')
  vi.setSystemTime(t0 + 25 * 60 * 1000) // 20 minutes spent paused after 5 minutes of focus
  const completeTimer = vi.fn()
  usePomodoroStore.setState({
    isRunning: false,
    isPaused: true,
    timerMode: 'focus',
    currentTask: '线性代数',
    currentBackendId: 88,
    duration: 25,
    remainingTime: 20 * 60,
    startedAt: t0,
    pausedAt: t0 + 5 * 60 * 1000,
    pausedTotalMs: 0,
    cancelAccidentalStart: vi.fn(() => false),
    completeTimer,
  })
  await render()

  await clickFocusButton('结束')
  const interruptedOption = [...document.body.querySelectorAll('button, label, [role="radio"]')].find(
    el => el.textContent?.includes('临时有事，被打断了'),
  ) as HTMLElement
  expect(interruptedOption).toBeTruthy()
  await act(async () => { interruptedOption.click() })

  const confirmBtn = [...document.body.querySelectorAll('button')].find(b => b.textContent?.trim() === '结束这一轮')!
  await act(async () => { confirmBtn.click() })

  expect(completeTimer).toHaveBeenCalledWith(undefined, {
    startBreak: false,
    completed: false,
    stopReason: 'interrupted',
  })
  expect(coachMocks.evaluateCoach).toHaveBeenCalledWith(expect.objectContaining({
    event: expect.objectContaining({
      event_type: 'pomodoro.interrupted',
      payload: expect.objectContaining({
        pomodoro_id: 88,
        actual_minutes: 5,
        stop_reason: 'interrupted',
      }),
    }),
  }))
})

it('freezes auto-completion while stop-reason dialog is open and resumes when cancelled', async () => {
  vi.useFakeTimers()
  const t0 = Date.parse('2026-05-23T10:00:00Z')
  vi.setSystemTime(t0)
  usePomodoroStore.setState({
    isRunning: true,
    isPaused: false,
    timerMode: 'focus',
    currentTask: '算法题',
    duration: 1,
    remainingTime: 5,
    startedAt: t0 - 55 * 1000,
    pausedAt: null,
    pausedTotalMs: 0,
  })
  await render()

  // Opening the stop dialog pauses the running timer immediately
  await clickFocusButton('结束')
  expect(usePomodoroStore.getState().isPaused).toBe(true)
  expect(usePomodoroStore.getState().isRunning).toBe(false)

  // Advancing past the original deadline while reading stop reasons must NOT auto-complete
  vi.advanceTimersByTime(30 * 1000)
  act(() => { usePomodoroStore.getState().tick() })
  expect(usePomodoroStore.getState().records).toHaveLength(0)
  expect(usePomodoroStore.getState().pendingCompletion).toBeNull()

  // Clicking "继续专注" closes the dialog and resumes the timer
  const resumeBtn = [...document.body.querySelectorAll('button')].find(b => b.textContent?.trim() === '继续专注')!
  await act(async () => { resumeBtn.click() })
  expect(usePomodoroStore.getState().isRunning).toBe(true)
  expect(usePomodoroStore.getState().isPaused).toBe(false)
})

it('shows overtime confirmation actions when a focus session expired during sleep', async () => {
  const resolveOvertime = vi.fn()
  usePomodoroStore.setState({
    isRunning: false,
    isPaused: true,
    timerMode: 'focus',
    currentTask: '操作系统',
    duration: 25,
    remainingTime: 0,
    needsOvertimeConfirm: true,
    resolveOvertime,
  })
  await render()

  expect(host.textContent).toContain('这轮专注已超时结束，未自动计入统计')
  expect(host.textContent).toContain('操作系统')
  await clickFocusButton('记为已完成')
  expect(resolveOvertime).toHaveBeenCalledWith('completed')
  await clickFocusButton('记为已中断')
  expect(resolveOvertime).toHaveBeenCalledWith('interrupted')
  await clickFocusButton('放弃本轮')
  expect(resolveOvertime).toHaveBeenCalledWith('discard')
})

it('syncs PomodoroTicker state from window storage events without double-chiming', async () => {
  setApiSessionUser(101)
  await switchPomodoroAccount(101)
  usePomodoroStore.getState().startTimer('跨标签专注', 25)

  await act(async () => root.render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/pomodoro']}>
        <TooltipProvider>
          <PomodoroTicker />
        </TooltipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  ))

  const key = 'pomodoro-storage:user:101'
  const syncedPayload = JSON.stringify({
    state: {
      isRunning: false,
      isPaused: false,
      remainingTime: 1500,
      currentTask: '',
      pendingCompletion: {
        id: 'other-tab-done',
        taskName: '跨标签专注',
        duration: 25,
        completed: true,
        completedAt: '2026-05-23T10:25:00.000Z',
        date: '2026-05-23',
      },
      records: [],
    },
    version: 0,
  })
  localStorage.setItem(key, syncedPayload)
  await act(async () => {
    window.dispatchEvent(new StorageEvent('storage', { key, newValue: syncedPayload }))
    await Promise.resolve()
  })

  expect(usePomodoroStore.getState().isRunning).toBe(false)
  expect(usePomodoroStore.getState().pendingCompletion?.id).toBe('other-tab-done')
  expect(feedbackMocks.signalFocusCompletion).not.toHaveBeenCalled()
})

it('updates the countdown clock on remainingTime ticks without recomputing page statistics', async () => {
  const realGetStats = usePomodoroStore.getState().getStats
  const getStatsSpy = vi.fn(() => realGetStats())
  usePomodoroStore.setState({
    isRunning: true,
    isPaused: false,
    timerMode: 'focus',
    currentTask: '编译原理',
    duration: 25,
    remainingTime: 1500,
    getStats: getStatsSpy,
  })
  await render()
  expect(host.textContent).toContain('25:00')
  const callsAfterMount = getStatsSpy.mock.calls.length

  for (const nextSeconds of [1499, 1498, 1497]) {
    act(() => {
      usePomodoroStore.setState({ remainingTime: nextSeconds })
    })
  }
  expect(host.textContent).toContain('24:57')
  expect(getStatsSpy.mock.calls.length).toBe(callsAfterMount)
})

it('lets the user customize break duration and organize todos in 2-level sets', async () => {
  usePomodoroStore.setState({ isRunning: false, isPaused: false, timerMode: 'focus', needsOvertimeConfirm: false, breakDuration: 5 })
  await render()
  expect(host.textContent).toContain('休息 5 分钟')

  const breakToggle = host.querySelector<HTMLButtonElement>('button[aria-label="调整休息时长"]')
  expect(breakToggle).toBeTruthy()
  await act(async () => { breakToggle!.click() })
  const popover = host.querySelector<HTMLElement>('[role="dialog"][aria-label="休息时长设置"]')
  expect(popover).toBeTruthy()
  const preset10 = [...popover!.querySelectorAll<HTMLButtonElement>('button')].find(b => b.textContent?.trim() === '10m')
  expect(preset10).toBeTruthy()
  await act(async () => { preset10!.click() })
  expect(usePomodoroStore.getState().breakDuration).toBe(10)
  expect(host.textContent).toContain('休息 10 分钟')

  const slider = popover!.querySelector<HTMLInputElement>('input[aria-label="自定义休息分钟数"]')
  expect(slider).toBeTruthy()

  const newSetBtn = host.querySelector<HTMLButtonElement>('button[aria-label="新建待办集"]')
  expect(newSetBtn).toBeTruthy()
  await act(async () => { newSetBtn!.click() })
  const setInput = document.querySelector<HTMLInputElement>('#ft-set')
  expect(setInput).toBeTruthy()
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set
  await act(async () => {
    setter?.call(setInput, '学习 Agent')
    setInput!.dispatchEvent(new Event('input', { bubbles: true }))
  })
  const createSetSubmit = [...document.querySelectorAll<HTMLButtonElement>('button')].find(b => b.textContent?.trim() === '创建')
  expect(createSetSubmit).toBeTruthy()
  await act(async () => { createSetSubmit!.click() })
  expect(host.textContent).toContain('学习 Agent')
  expect(host.textContent).toContain('查看此待办集统计')

  const filterBar = host.querySelector('[role="tablist"][aria-label="待办集筛选"]')
  const allChip = [...(filterBar?.querySelectorAll('button') ?? [])].find(b => b.textContent?.trim() === '全部')
  expect(allChip).toBeTruthy()
  await act(async () => { allChip!.click() })

  const addInSetBtn = host.querySelector<HTMLButtonElement>('button[aria-label="在「学习 Agent」新增待办"]')
  expect(addInSetBtn).toBeTruthy()
  await act(async () => { addInSetBtn!.click() })
  const taskInput = document.querySelector<HTMLInputElement>('#ft-title')
  expect(taskInput).toBeTruthy()
  await act(async () => {
    setter?.call(taskInput, '精读第 2 章')
    taskInput!.dispatchEvent(new Event('input', { bubbles: true }))
  })
  const saveTaskBtn = [...document.querySelectorAll<HTMLButtonElement>('button')].find(b => b.textContent?.trim() === '保存')
  expect(saveTaskBtn).toBeTruthy()
  await act(async () => { saveTaskBtn!.click() })
  expect(host.textContent).toContain('精读第 2 章')
})
