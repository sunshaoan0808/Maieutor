import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '../../ui'
import type { CoachNudge } from '../../services/coachApi'
import { CoachSuggestion } from './CoachSuggestion'

const api = vi.hoisted(() => ({
  listCoachNudges: vi.fn(), recordCoachNudgeFeedback: vi.fn(),
  startCoachNudgeAction: vi.fn(), getCoachNudgeDraft: vi.fn(),
  confirmCoachNudgeDraft: vi.fn(), getCoachPersonas: vi.fn(),
  markCoachNudgeShown: vi.fn(),
  isSilentPrepNudge: (nudge: CoachNudge | null | undefined) => Boolean(
    nudge && (
      nudge.channel === 'silent_prep'
      || nudge.explainability?.delivery_mode === 'silent_prep'
      || nudge.explainability?.proactive?.delivery_mode === 'silent_prep'
    ),
  ),
}))
const auth = vi.hoisted(() => ({ user: { id: 777 } }))
vi.mock('../../services/coachApi', () => api)
vi.mock('../../stores/authStore', () => ({
  useAuthStore: (selector: (state: typeof auth) => unknown) => selector(auth),
}))
vi.mock('../../app/shell/shellStore', () => ({
  useShell: { getState: () => ({ openSettings: vi.fn() }) },
}))

function nudge(draft = false): CoachNudge {
  const now = new Date()
  return {
    id: 'cn_p4', skill_id: 'learning_priority', status: 'pending',
    title: '复习建议', body: '今天做两道检索练习。',
    priority: 'medium', channel: 'agent_panel',
    suggested_action: { type: draft ? 'create_daily_plan_draft' : 'open_route', label: '去练习', route: '/review' },
    route: '/review', requires_confirmation: draft,
    draft: draft ? { intent: 'add_daily_plan_items', items: [{ title: '练习Tool Calling', planned_date: '2026-11-13' }] } : null,
    explainability: { proactive: { window_key: 'midday' }, sources: [{ title: '最近一次评估' }] },
    created_at: now.toISOString(),
    expires_at: new Date(now.valueOf() + 60_000).toISOString(),
  } as CoachNudge
}

let client: QueryClient
let root: Root
let host: HTMLDivElement
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.clearAllMocks()
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  api.getCoachPersonas.mockResolvedValue([{ id: 'warm', name: '温和前辈', active: true }])
  api.recordCoachNudgeFeedback.mockResolvedValue({ ok: true })
  api.markCoachNudgeShown.mockResolvedValue({ id: 'cn_p4', status: 'shown' })
})
afterEach(async () => {
  await act(async () => { root.unmount() })
  client.clear()
  host.remove()
})

async function renderCard() {
  await act(async () => {
    root.render(<MemoryRouter><QueryClientProvider client={client}>
      <TooltipProvider><CoachSuggestion /></TooltipProvider>
    </QueryClientProvider></MemoryRouter>)
  })
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
}

function findButton(label: string): HTMLButtonElement {
  const element = Array.from(document.querySelectorAll('button'))
    .find(button => button.textContent?.includes(label)) as HTMLButtonElement | undefined
  if (!element) throw new Error('Button missing: ' + label)
  return element
}
async function click(label: string) {
  const button = findButton(label)
  await act(async () => { button.click(); await new Promise(resolve => setTimeout(resolve, 0)) })
}

it('shows only one proactive suggestion, reports exposure once, and persists later feedback', async () => {
  api.listCoachNudges.mockResolvedValue([nudge()])
  await renderCard()
  expect(host.textContent).toContain('今天做两道检索练习')
  expect(host.textContent).toContain('最近一次评估')
  expect(host.textContent).toContain('温和前辈')
  expect(api.markCoachNudgeShown).toHaveBeenCalledTimes(1)
  expect(api.markCoachNudgeShown).toHaveBeenCalledWith('cn_p4')
  await click('稍后')
  expect(api.recordCoachNudgeFeedback).toHaveBeenCalledWith('cn_p4', { outcome: 'later' })
  expect(host.textContent).toContain('稍后再提醒')
})

it('hides silent_prep nudges on today and never reports exposure for them', async () => {
  const silent = { ...nudge(), id: 'cn_silent', channel: 'silent_prep' as const }
  api.listCoachNudges.mockResolvedValue([silent])
  await renderCard()
  expect(host.textContent).toBe('')
  expect(api.markCoachNudgeShown).not.toHaveBeenCalled()
})

it('hands open_coach_prompt directly into coach chat on click', async () => {
  const chatNudge: CoachNudge = {
    ...nudge(),
    id: 'cn_chat',
    body: '你昨晚刚理清回表，为什么 InnoDB 二级索引不直接存整行数据？',
    route: '/?ask=%E4%B8%BA%E4%BB%80%E4%B9%88%E4%BA%8C%E7%BA%A7%E7%B4%A2%E5%BC%95%E4%B8%8D%E5%AD%98%E6%95%B4%E8%A1%8C&context=InnoDB',
    suggested_action: {
      type: 'open_coach_prompt',
      route: '/?ask=%E4%B8%BA%E4%BB%80%E4%B9%88%E4%BA%8C%E7%BA%A7%E7%B4%A2%E5%BC%95%E4%B8%8D%E5%AD%98%E6%95%B4%E8%A1%8C&context=InnoDB',
    },
  }
  api.listCoachNudges.mockResolvedValue([chatNudge])
  api.startCoachNudgeAction.mockResolvedValue({ attempt: { id: 'ca-chat' }, nudge: chatNudge })
  await renderCard()
  expect(host.textContent).toContain('直接答一句')
  await click('直接答一句')
  expect(api.startCoachNudgeAction).toHaveBeenCalledWith('cn_chat')
})

it('never writes a plan before explicit dialog confirmation', async () => {
  const item = nudge(true)
  api.listCoachNudges.mockResolvedValue([item])
  api.getCoachNudgeDraft.mockResolvedValue({ nudge: item, draft: item.draft })
  api.startCoachNudgeAction.mockResolvedValue({ attempt: { id: 'attempt-1' }, nudge: item })
  api.confirmCoachNudgeDraft.mockResolvedValue({ ok: true })
  await renderCard()
  await click('查看调整方案')
  expect(api.getCoachNudgeDraft).toHaveBeenCalledWith('cn_p4')
  expect(document.body.textContent).toContain('练习Tool Calling')
  expect(api.startCoachNudgeAction).not.toHaveBeenCalled()
  expect(api.confirmCoachNudgeDraft).not.toHaveBeenCalled()
  await click('确认保存')
  expect(api.startCoachNudgeAction).toHaveBeenCalledWith('cn_p4')
  expect(api.confirmCoachNudgeDraft).toHaveBeenCalledWith('cn_p4', 'attempt-1')
})
