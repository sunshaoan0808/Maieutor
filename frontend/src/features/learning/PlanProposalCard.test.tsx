import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, afterEach, expect, it, vi } from 'vitest'
import { useLocaleStore } from '../../i18n'
import type { ChatActionDraft } from '../../services/chatApi'
import { ActionDraftCards } from '../coach/ActionDraftCards'

const mocks = vi.hoisted(() => ({ get: vi.fn(), apiFetch: vi.fn(), open: vi.fn() }))
vi.mock('../../services/planProposalApi', () => ({ getStudyPlanProposal: mocks.get }))
vi.mock('../../services/apiClient', () => ({
  apiFetch: mocks.apiFetch,
  getApiErrorMessage: (error: unknown) => error instanceof Error ? error.message : 'Network error',
}))
vi.mock('./PlanProposalSheet', () => ({
  PlanProposalSheet: ({ proposalId, onClose }: { proposalId: number | null; onClose: () => void }) => (
    <div role="dialog" aria-label="plan sheet">
      <p>Viewing plan #{proposalId}</p>
      <button type="button" onClick={() => { mocks.open(); onClose() }}>Close</button>
    </div>
  ),
}))

const options = [
  { key:'a',label:'Steady',summary:'Three days per week',recommended:false,
    preview:{tasks:[{title:'Chapter one',planned_date:'2026-11-10',task_type:'learn'}],
      finish_date:'2026-11-10',sessions:1},params:null },
  { key:'b',label:'Weekend',summary:'Saturday and Sunday',recommended:true,
    preview:{tasks:[{title:'Chapter two',planned_date:'2026-11-15',task_type:'learn'}],
      finish_date:'2026-11-15',sessions:1},params:null },
]
const plan = {
  id:72,status:'pending',source:'coach',material_id:null,goal_id:null,
  payload:{material_title:'My project',goal_title:'Learn',recommended_key:'b',options,chapters:[]},
}
const draft: ChatActionDraft = {
  id:18,conversation_id:7,tool_call_id:'call-18',
  intent:'propose_study_plan',payload:{goal_title:'Learn'},status:'pending',
  result:{proposal_id:72,status:'waiting_for_user'},
}
let root:Root
let host:HTMLDivElement
let qc:QueryClient
const buttons = () => [...document.querySelectorAll('button')]
const flush = async () => {
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 40)) })
}
const render = async (drafts:ChatActionDraft[]) => {
  await act(async () => root.render(
    <QueryClientProvider client={qc}><ActionDraftCards drafts={drafts} /></QueryClientProvider>))
  await flush()
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  useLocaleStore.getState().setLocale('en-US')
  mocks.get.mockReset().mockResolvedValue(plan)
  mocks.apiFetch.mockReset().mockResolvedValue({ status:'dismissed' })
  mocks.open.mockReset()
  qc=new QueryClient({defaultOptions:{queries:{retry:false,staleTime:0}}})
  host=document.createElement('div');document.body.append(host);root=createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove();qc.clear()
  useLocaleStore.getState().setLocale('zh-CN')
})

it('shows recommended tradeoff cards and opens a full review instead of instant saving', async () => {
  await render([draft])
  expect(host.textContent).toContain('Study plan options')
  expect(host.textContent).toContain('Steady')
  expect(host.textContent).toContain('Weekend')
  expect(host.textContent).toContain('Recommended')
  expect(host.textContent).toContain('Saturday and Sunday')
  expect(buttons().some(btn => btn.textContent?.includes('Confirm & save'))).toBe(false)
  await act(async () => buttons().find(btn => btn.textContent?.includes('Review full plan'))!.click())
  expect(document.querySelector('[role="dialog"]')?.textContent).toContain('Viewing plan #72')
  expect(mocks.apiFetch).not.toHaveBeenCalled()
})

it('never includes plan card inside generic Confirm all drafts', async () => {
  const note:ChatActionDraft = {
    id:25,conversation_id:7,tool_call_id:'note-1',intent:'create_note',
    payload:{title:'Remember',content:'Study a little each day'},status:'pending',
  }
  await render([draft,note])
  expect(buttons().some(btn => btn.textContent?.includes('Confirm all'))).toBe(false)
  expect(buttons().filter(btn => btn.textContent?.includes('Confirm & save'))).toHaveLength(1)
  expect(host.textContent).toContain('Review full plan')
})

it('distinguishes superseded plans and refuses to open an invalid old draft', async () => {
  mocks.get.mockResolvedValue({...plan,status:'superseded'})
  await render([draft])
  expect(host.textContent).toContain('Replaced by a newer plan')
  expect(buttons().some(btn => btn.textContent?.includes('Review full plan'))).toBe(false)
  expect(buttons().some(btn => btn.textContent?.includes('Not this plan'))).toBe(false)
})

it('offers dismissal and updates the stored plan status', async () => {
  mocks.apiFetch.mockImplementation(async () => {
    mocks.get.mockResolvedValue({...plan,status:'dismissed'})
    return {status:'dismissed'}
  })
  await render([draft])
  await act(async () => buttons().find(btn => btn.textContent?.includes('Not this plan'))!.click())
  expect(mocks.apiFetch).toHaveBeenCalledWith('/api/chat/action-drafts/18/dismiss', {method:'POST'})
  expect(host.textContent).toContain('Proposal dismissed')
})

it('labels plan review correctly in Chinese', async () => {
  act(() => useLocaleStore.getState().setLocale('zh-CN'))
  await render([draft])
  expect(host.textContent).toContain('学习方案草案')
  expect(host.textContent).toContain('查看完整方案')
  expect(host.textContent).toContain('不用这个方案')
})
