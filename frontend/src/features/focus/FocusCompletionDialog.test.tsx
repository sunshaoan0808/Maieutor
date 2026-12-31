import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, afterEach, expect, it, vi } from 'vitest'
import { FocusCompletionDialog } from './FocusCompletionDialog'
import { useLocaleStore } from '../../i18n'
import { usePomodoroStore, type PomodoroRecord } from '../../stores/pomodoroStore'
import { TooltipProvider } from '../../ui'

const api = vi.hoisted(() => ({
  complete: vi.fn(async () => ({ task: { id: 42, status: 'completed' } })),
  update: vi.fn(), adopted: vi.fn(async () => true),
}))
vi.mock('../../services/goalApi', () => ({
  getGoalTask: async () => ({ id: 42, goal_id: 1, title: 'Chapter', status: 'in_progress', task_type: 'learn' }),
  updateGoalTask: api.update,
}))
vi.mock('../../services/studySessionApi', () => ({ completeStudySession: api.complete }))
vi.mock('../../sync/adoptServerTask', () => ({ adoptServerTask: api.adopted }))
vi.mock('../learning/EvalDialog', () => ({ EvalDialog: (p: any) => p.open
  ? <div data-eval-session={p.studySessionId}><button onClick={() => p.onOpenChange(false)}>Cancel evaluation</button><button onClick={p.onSkip}>Skip evaluation</button></div> : null }))
let root: Root, host: HTMLDivElement, client: QueryClient
const record: PomodoroRecord = { id: 'focus-1', taskId: 42, studySessionId: 91, taskName: 'Chapter', duration: 25, completed: true, completedAt: new Date().toISOString(), date: new Date().toISOString().slice(0, 10) }
beforeEach(async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.clearAllMocks()
  usePomodoroStore.setState({ ...usePomodoroStore.getInitialState(), records: [record], pendingCompletion: record })
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  host = document.createElement('div'); document.body.append(host); root = createRoot(host)
  await act(async () => root.render(<QueryClientProvider client={client}><MemoryRouter><TooltipProvider><FocusCompletionDialog record={record} /></TooltipProvider></MemoryRouter></QueryClientProvider>))
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
})
afterEach(() => { act(() => root.unmount()); host.remove(); client.clear(); usePomodoroStore.setState(usePomodoroStore.getInitialState()); useLocaleStore.getState().setLocale('zh-CN') })
const click = async (text: string) => { await act(async () => Array.from(document.querySelectorAll('button')).find(b => b.textContent === text)!.click()) }
it('opening and canceling explanation preserves the study session and summary', async () => {
  await click('讲讲学到了什么')
  expect(document.querySelector('[data-eval-session]')?.getAttribute('data-eval-session')).toBe('91')
  expect(api.complete).not.toHaveBeenCalled()
  await click('Cancel evaluation')
  expect(usePomodoroStore.getState().pendingCompletion?.id).toBe(record.id)
  expect(api.complete).not.toHaveBeenCalled()
  expect(document.querySelector('[data-feedback="result"]')?.textContent).toContain('25')
})
it('explicit completion finishes the original study session and adopts its task', async () => {
  await click('标记任务完成')
  expect(api.complete).toHaveBeenCalledWith(91, { reason: 'completed', mark_task_completed: true })
  expect(api.update).not.toHaveBeenCalled()
  expect(api.adopted).toHaveBeenCalledWith({ id: 42, status: 'completed' })
  expect(usePomodoroStore.getState().pendingCompletion).toBeNull()
})
it('free-form focus completion promotes break and keep focusing without a blind coach prompt', async () => {
  const freeRecord: PomodoroRecord = {
    id: 'focus-free-1',
    taskId: undefined,
    taskName: '自由专注',
    duration: 25,
    completed: true,
    completedAt: new Date().toISOString(),
    date: new Date().toISOString().slice(0, 10),
  }
  usePomodoroStore.setState({ ...usePomodoroStore.getInitialState(), records: [freeRecord], pendingCompletion: freeRecord })
  await act(async () => root.render(<QueryClientProvider client={client}><MemoryRouter><TooltipProvider><FocusCompletionDialog record={freeRecord} /></TooltipProvider></MemoryRouter></QueryClientProvider>))
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })

  const actionTexts = Array.from(document.querySelectorAll('[data-feedback="next"] button')).map(b => b.textContent?.trim())
  expect(actionTexts).toEqual(['休息 5 分钟', '继续专注'])
  expect(actionTexts).not.toContain('问教练：帮我检查一下刚学的')
  expect(actionTexts).not.toContain('讲讲学到了什么')
  expect(actionTexts).not.toContain('标记任务完成')
  expect(document.querySelector('[data-active-rest-cue="true"]')?.textContent).toContain('小憩 5 分钟回血')
})

it('shows active-rest cue when today minutes reach 50 even for shorter sessions, and hides it for short low-total sprints or fatigue', async () => {
  const today = new Date().toISOString().slice(0, 10)
  const shortRecord: PomodoroRecord = {
    id: 'focus-short-1',
    taskId: undefined,
    taskName: '自由专注',
    duration: 15,
    completed: true,
    completedAt: new Date().toISOString(),
    date: today,
  }
  usePomodoroStore.setState({ ...usePomodoroStore.getInitialState(), records: [shortRecord], pendingCompletion: shortRecord })
  await act(async () => root.render(<QueryClientProvider client={client}><MemoryRouter><TooltipProvider><FocusCompletionDialog record={shortRecord} /></TooltipProvider></MemoryRouter></QueryClientProvider>))
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
  expect(document.querySelector('[data-active-rest-cue="true"]')).toBeNull()

  const priorRecord: PomodoroRecord = {
    id: 'focus-prior-1',
    taskId: undefined,
    taskName: '先前的专注',
    duration: 40,
    completed: true,
    completedAt: new Date().toISOString(),
    date: today,
  }
  usePomodoroStore.setState({ ...usePomodoroStore.getInitialState(), records: [priorRecord, shortRecord], pendingCompletion: shortRecord })
  await act(async () => root.render(<QueryClientProvider client={client}><MemoryRouter><TooltipProvider><FocusCompletionDialog record={shortRecord} /></TooltipProvider></MemoryRouter></QueryClientProvider>))
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
  expect(document.querySelector('[data-active-rest-cue="true"]')?.textContent).toContain('主动离开屏幕小憩 5 分钟回血')

  await act(async () => root.render(<QueryClientProvider client={client}><MemoryRouter><TooltipProvider><FocusCompletionDialog record={record} closureState="fatigued" /></TooltipProvider></MemoryRouter></QueryClientProvider>))
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
  expect(document.querySelector('[data-active-rest-cue="true"]')).toBeNull()
  expect(document.querySelector('[data-closure-note="fatigued"]')).toBeTruthy()
})

it('localizes the active-rest cue in English mode', async () => {
  useLocaleStore.getState().setLocale('en-US')
  await act(async () => root.render(<QueryClientProvider client={client}><MemoryRouter><TooltipProvider><FocusCompletionDialog record={record} /></TooltipProvider></MemoryRouter></QueryClientProvider>))
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
  expect(document.querySelector('[data-active-rest-cue="true"]')?.textContent).toContain('5-minute recharge')
})
