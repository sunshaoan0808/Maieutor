import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, afterEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '../../ui'
import { useLocaleStore } from '../../i18n'
import { PlanProposalSheet } from './PlanProposalSheet'

const mocks = vi.hoisted(() => ({
  get: vi.fn(), preview: vi.fn(), confirm: vi.fn(),
  sync: vi.fn(),
}))
vi.mock('../../services/planProposalApi', () => ({
  getStudyPlanProposal: mocks.get,
  previewStudyPlan: mocks.preview,
  confirmStudyPlan: mocks.confirm,
}))
vi.mock('../../sync/SyncEngine', () => ({ syncEngine: { syncAll: mocks.sync } }))

const day = '2026-10-15'
const chapters = [
  { id: 15, title: 'Vectors', estimate: null, coverage: null, confidence: null },
  { id: 16, title: 'Matrices', estimate: null, coverage: null, confidence: null },
  { id: 17, title: 'Determinants', estimate: null, coverage: null, confidence: null },
]
const baseParams = {
  weekdays: [0,1,2,3,4], per_session: 1,
  start_date: '2026-11-02', chapter_ids: [15,16,17], deadline: null,
}
const baseSchedule = {
  tasks: chapters.map((ch, index) => ({
    chapter_id: ch.id, title: 'Study: ' + ch.title, task_type: 'learn',
    planned_date: ['2026-11-02','2026-11-03','2026-11-04'][index],minutes: 25,
  })),
  sessions: 3, finish_date: '2026-11-04', minutes_per_session: 25,
  deadline: null, warnings: [],
}
const proposal = {
  id: 14, material_id: 4, goal_id: null, source: 'material_start',
  status: 'pending', revision: 1, preview_hash: null,
  expires_at: '2026-10-21T12:00:00Z', created_at: day, decision: null, result: null,
  payload: {
    material_title: 'Linear algebra', goal_title: 'Study: Linear algebra',
    recommended_key: 'steady', existing_goal_title: null,
    chapters,
    options: [
      { key: 'steady', label: 'Steady', summary: 'Weekdays', recommended: true,
        params: baseParams, preview: baseSchedule },
      { key: 'relaxed', label: 'Relaxed', summary: 'Three study days', recommended: false,
        params: { ...baseParams, weekdays: [0,2,4] }, preview: baseSchedule },
    ],
  },
}
const accepted = {
  status: 'confirmed', proposal_id: 14,
  goal: { id: 101, title: 'Study: Linear algebra', material_id: 4 },
  goal_id: 101, task_ids: [201,202,203],
  tasks: baseSchedule.tasks.map((task,index) => ({ ...task, id:201+index,goal_id:101,status:'pending' })),
  first_task: { ...baseSchedule.tasks[0],id:201,goal_id:101 },
}

let root: Root
let host: HTMLDivElement
let client: QueryClient
let onClose: () => void
const dialog = () => document.querySelector<HTMLElement>('[role="dialog"]')!
const button = (label: string) => [...document.querySelectorAll<HTMLButtonElement>('button')]
  .find(b => b.textContent?.includes(label))!
const pause = async () => {
  // Flush React's async Query render *before* advancing real debounce time.
  // Holding act open during the timeout delays the effect until after it.
  await act(async () => { await Promise.resolve() })
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 70)) })
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 500)) })
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  useLocaleStore.getState().setLocale('en-US')
  mocks.get.mockReset().mockResolvedValue(proposal)
  mocks.preview.mockReset().mockImplementation(async (_id, key, revision, adjustments) => {
    const tasks = baseSchedule.tasks.filter(task => adjustments.chapter_ids.includes(task.chapter_id))
    return {
      ...baseSchedule, id: 14, status: 'pending', revision: revision+1,
      preview_hash: 'a'.repeat(64), tasks, sessions: tasks.length,
      decision: { option_key: key, params: { ...baseParams, ...adjustments }, goal_title: adjustments.goal_title },
    }
  })
  mocks.confirm.mockReset().mockResolvedValue(accepted)
  mocks.sync.mockReset().mockResolvedValue(undefined)
  onClose = vi.fn()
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
  useLocaleStore.getState().setLocale('zh-CN')
})
const render = async () => {
  await act(async () => {
    root.render(<QueryClientProvider client={client}><TooltipProvider>
      <PlanProposalSheet proposalId={14} onClose={onClose} />
    </TooltipProvider></QueryClientProvider>)
  })
}

it('never creates goals when viewing or dismissing the proposal', async () => {
  await render()
  expect(dialog()).toBeTruthy()
  expect(button('Create goal').disabled).toBe(true)
  await pause()
  expect(mocks.preview).toHaveBeenCalled()
  expect(button('Create goal').disabled).toBe(false)
  await act(async () => button('Not now').click())
  expect(onClose).toHaveBeenCalledTimes(1)
  expect(mocks.confirm).not.toHaveBeenCalled()
})

it('adjusts selected chapters and confirms only the latest saved preview hash', async () => {
  await render()
  await pause()
  await act(async () => button('Adjust').click())
  const input = dialog().querySelector<HTMLInputElement>('input[type="checkbox"]')!
  await act(async () => input.click())
  expect(button('Create goal').disabled).toBe(true)
  await pause()
  expect(mocks.preview.mock.lastCall?.[3].chapter_ids).toEqual([16,17])
  expect(button('Create goal and 2 tasks')).toBeTruthy()
  await act(async () => button('Create goal and 2 tasks').click())
  expect(mocks.confirm).toHaveBeenCalledTimes(1)
  const responses = mocks.preview.mock.results
  const lastPreview = await responses[responses.length - 1].value
  expect(mocks.confirm.mock.calls[0].slice(0,3)).toEqual([
    14, lastPreview.revision, lastPreview.preview_hash,
  ])
  expect(mocks.sync).toHaveBeenCalled()
  expect(dialog().textContent).toContain('Study plan created')
})

it('never lets an invalid preview create tasks', async () => {
  mocks.preview.mockRejectedValue(new Error('network outage'))
  await render()
  await pause()
  expect(button('Create goal').disabled).toBe(true)
  expect(mocks.confirm).not.toHaveBeenCalled()
})

it('previews a fixed practice-task batch without irrelevant chapter or weekday controls', async () => {
  const tasks = [
    { title: 'Practice algebra', task_type: 'practice', planned_date: day,
      description: 'Five questions', chapter_id: null, minutes: null },
    { title: 'Practice vectors', task_type: 'practice', planned_date: day,
      description: 'Five questions', chapter_id: null, minutes: null },
  ]
  const fixed = {
    ...proposal, source: 'training_tasks',
    payload: { ...proposal.payload, chapters: [], recommended_key: 'proposed',
      options: [{ key: 'proposed', label: 'Practice suggestions',
        summary: 'Focus on mistakes', recommended: true, kind: 'custom_tasks',
        params: null, preview: { ...baseSchedule, tasks, sessions: 1 } }] },
  }
  mocks.get.mockResolvedValue(fixed)
  mocks.preview.mockImplementation(async (_id, key, revision, adjustments) => ({
    ...baseSchedule, tasks, sessions: 1,
    id: 14, status: 'pending', revision: revision + 1,
    preview_hash: 'b'.repeat(64),
    decision: { option_key: key, goal_title: adjustments.goal_title },
  }))
  await render()
  await pause()
  expect(dialog().textContent).toContain('Practice algebra')
  expect(dialog().textContent).toContain('Practice vectors')
  expect(dialog().textContent).not.toContain('I have a deadline')
  expect(dialog().textContent).not.toContain('chapters to study')
  expect(button('Create goal and 2 tasks').disabled).toBe(false)
  await act(async () => button('Adjust').click())
  expect(dialog().textContent).toContain('Goal title')
  expect(dialog().textContent).not.toContain('Study days')
  await act(async () => button('Not now').click())
  expect(mocks.confirm).not.toHaveBeenCalled()
})

it('previews original and new task dates; confirms unchanged tasks and reports skipped conflicts', async () => {
  const changed = [
    { task_id: 9, title: 'Study geometry', task_type: 'learn',
      planned_date: '2026-11-02', from_date: '2026-11-24', sync_version: 1,
      priority: 95, chapter_id: null },
    { task_id: 10, title: 'Recall vectors', task_type: 'review',
      planned_date: '2026-11-02', from_date: '2026-11-25', sync_version: 2,
      priority: 93, chapter_id: null },
  ]
  const row = {
    ...proposal, source: 'adaptive_replan',goal_id: 101,
    payload: { ...proposal.payload, chapters: [], recommended_key: 'proposed',
      options: [{ key: 'proposed', label: 'Adaptive dates', summary: 'Weak topics first',
        recommended: true, kind: 'reschedule', params: null,
        preview: { ...baseSchedule, tasks: changed, sessions: 1 } }] },
  }
  mocks.get.mockResolvedValue(row)
  mocks.preview.mockImplementation(async (_id, key, revision, adjustments) => {
    expect(adjustments).toEqual({})
    return { ...baseSchedule, tasks: changed, sessions: 1,
      id: 14, status: 'pending', revision: revision+1,
      preview_hash: 'c'.repeat(64),
      decision: { option_key: key, goal_title: 'Existing goal' },
    }
  })
  mocks.confirm.mockResolvedValue({ ...accepted, tasks: [], first_task: null,
    rescheduled: 1, changed: [{ task_id: 9, title: changed[0].title,
      from_date: changed[0].from_date, planned_date: changed[0].planned_date }],
    skipped: [{ task_id: 10, title: changed[1].title, reason: 'changed' }],
  })
  await render()
  await pause()
  expect(dialog().textContent).toContain('→')
  expect(dialog().textContent).toContain('Study geometry')
  expect(dialog().textContent).not.toContain('I have a deadline')
  expect(dialog().querySelector('button[aria-expanded]')).toBeNull()
  expect(button('Confirm 2 date changes').disabled).toBe(false)
  await act(async () => button('Confirm 2 date changes').click())
  expect(mocks.confirm).toHaveBeenCalledTimes(1)
  expect(dialog().textContent).toContain('Rescheduled 1 tasks')
  expect(dialog().textContent).toContain('Skipped 1 tasks')
  expect(dialog().textContent).toContain('Recall vectors')
})

it('switches mixed coach chapter and custom options without submitting hidden schedule fields', async () => {
  const projectTasks = [{
    title:'Build one learning demo',task_type:'practice',chapter_id:null,
    planned_date:'2026-11-06',minutes:null,
  }]
  const mixed = {
    ...proposal,source:'coach',
    payload:{...proposal.payload,recommended_key:'steady',options:[
      {...proposal.payload.options[0],kind:'chapter_schedule'},
      {key:'custom',label:'Project first',summary:'Build a demo before studying',
       recommended:false,kind:'custom_tasks',params:null,
       preview:{...baseSchedule,tasks:projectTasks,sessions:1}},
    ]},
  }
  mocks.get.mockResolvedValue(mixed)
  mocks.preview.mockImplementation(async (_id,key,revision,changes) => {
    const custom=key==='custom'
    if (custom) expect(changes).toEqual({goal_title:'Study: Linear algebra'})
    else expect(changes.chapter_ids).toEqual([15,16,17])
    return {
      ...baseSchedule, id:14,status:'pending',revision:revision+1,
      preview_hash:'f'.repeat(64),
      tasks:custom?projectTasks:baseSchedule.tasks,
      sessions:custom?1:3,
      decision:{option_key:key,goal_title:'Study: Linear algebra'},
    }
  })
  await render()
  await pause()
  await act(async () => dialog().querySelectorAll<HTMLButtonElement>('[role="radio"]')[1].click())
  expect(button('Create goal').disabled).toBe(true)
  await pause()
  expect(dialog().textContent).toContain('Build one learning demo')
  expect(button('Create goal and 1 tasks').disabled).toBe(false)
  await act(async () => button('Adjust').click())
  expect(dialog().textContent).toContain('Goal title')
  expect(dialog().textContent).not.toContain('Study days')
  await act(async () => dialog().querySelectorAll<HTMLButtonElement>('[role="radio"]')[0].click())
  await pause()
  expect(button('Create goal and 3 tasks').disabled).toBe(false)
  expect(dialog().textContent).toContain('Study days')
  expect(mocks.confirm).not.toHaveBeenCalled()
})
