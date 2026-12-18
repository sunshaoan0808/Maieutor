import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { Simulate } from 'react-dom/test-utils'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, afterEach, expect, it, vi } from 'vitest'
import { useLocaleStore } from '../../i18n'
import { EvalDialog } from './EvalDialog'
import { useAuthStore } from '../../stores/authStore'
import { setApiSessionUser } from '../../services/sessionScope'
import type { OfflineGoalTaskItem } from '../../hooks/useOfflineGoalTasks'
import { getTaskEvaluations, type OutputEvalResult } from '../../services/learningApi'
import { getGoalTask } from '../../services/goalApi'
import { submitEvaluationAttempt } from './evalAttempt'
vi.mock('../../services/learningApi', () => ({getTaskEvaluations:vi.fn()}))
vi.mock('../../services/goalApi', () => ({getGoalTask:vi.fn()}))
vi.mock('./evalAttempt', () => ({submitEvaluationAttempt:vi.fn()}))
vi.mock('../../sync/adoptServerTask', () => ({adoptServerTask:vi.fn().mockResolvedValue(true)}))
vi.mock('../../sync/SyncEngine', () => ({syncEngine:{syncAll:vi.fn()}}))
vi.mock('../../services/dailyFeedbackApi', () => ({notifyTaskCompleted:vi.fn()}))
const task = {_serverId:3, _serverVersion:1, _localId:'task-3', title:'Explain indexes', chapter_id:11} as OfflineGoalTaskItem
const result: OutputEvalResult = {evaluation_id:8, task_id:3, task_title:task.title, score:72,
  verdict:'需改进', passed:false, output_text:'My first answer', rubric:'Accuracy', grounding:'chapter_text',
  strengths:['Clear'], gaps:['Selectivity'], next_actions:['Try another example'],
  task:{id:3, sync_version:2} as OutputEvalResult['task'],
  comparison:{comparable:true, reason:null, changes:[{concept_id:1,name:'Indexes',before:'wrong',after:'partial',change:'improved'}]}}
let root: Root
let host: HTMLDivElement
const onEvaluated=vi.fn()
beforeEach(() => {
  localStorage.clear(); setApiSessionUser(7); useLocaleStore.getState().setLocale('zh-CN')
  useAuthStore.setState({user:{id:7} as never})
  vi.mocked(getTaskEvaluations).mockResolvedValue([])
  vi.mocked(getGoalTask).mockResolvedValue({ planner_origin: 'roadmap', roadmap_node_key: null } as never)
  vi.mocked(submitEvaluationAttempt).mockResolvedValue(result)
  host=document.createElement('div'); document.body.append(host); root=createRoot(host)
})
afterEach(() => {
  act(() => root.unmount()); host.remove()
  vi.clearAllMocks(); useAuthStore.setState({user:null}); setApiSessionUser(null)
})
async function render(dialogTask: OfflineGoalTaskItem = task) {
  await act(async () => root.render(<MemoryRouter><EvalDialog open onOpenChange={() => {}}
    task={dialogTask} studySessionId={9} onEvaluated={onEvaluated} onSkip={() => {}} /></MemoryRouter>))
}
async function click(label:string) {
  const button=Array.from(document.querySelectorAll('button')).find(b=>b.textContent?.trim()===label)
  expect(button).toBeTruthy()
  await act(async () => button!.click())
}
async function answer(text:string) {
  const input=document.querySelector<HTMLTextAreaElement>('#eval-output')!
  await act(async () => {input.value=text;Simulate.change(input)})
}
it('keeps the skip button for non-pilot tasks', async () => {
  await render()
  expect([...document.querySelectorAll('button')].some(b => b.textContent?.includes('跳过评估'))).toBe(true)
})
it('solder pilot tasks must pass evaluation and cannot be skipped', async () => {
  vi.mocked(getGoalTask).mockResolvedValue({
    planner_origin: 'roadmap', roadmap_node_key: 'solder-foundations',
  } as never)
  await render()
  await act(async () => { await Promise.resolve() })
  expect([...document.querySelectorAll('button')].some(b => b.textContent?.includes('跳过评估'))).toBe(false)
  expect(document.body.textContent).toContain('试点验收')
})
it('pilot goal tasks without a node key still require evaluation', async () => {
  vi.mocked(getGoalTask).mockResolvedValue({
    planner_origin: null, roadmap_node_key: null, pilot_gate: true,
  } as never)
  await render()
  await act(async () => { await Promise.resolve() })
  expect([...document.querySelectorAll('button')].some(b => b.textContent?.includes('跳过评估'))).toBe(false)
  expect(document.body.textContent).toContain('试点验收')
})
it('restores saved server feedback and shows factual change without a mastery percentage', async () => {
  vi.mocked(getTaskEvaluations).mockResolvedValue([result])
  await render()
  expect(document.body.textContent).toContain('与上次作答相比')
  expect(document.body.textContent).toContain('Selectivity')
  expect(document.body.textContent).toContain('本次反馈已保存')
  expect(document.querySelector('[data-feedback-comparison]')?.textContent).not.toContain('%')
  expect(onEvaluated).not.toHaveBeenCalled()
})
it('completed tasks can still show their saved evaluation history', async () => {
  vi.mocked(getTaskEvaluations).mockResolvedValue([{...result, score:89, passed:true}])
  await render({...task, status:'completed'} as OfflineGoalTaskItem)
  expect(document.body.textContent).toContain('本次反馈已保存')
  expect(document.body.textContent).toContain('89')
})
it('preserves a draft through close/reopen instead of replacing it with old server feedback', async () => {
  await render(); await answer('An unfinished explanation')
  act(() => root.unmount()); root=createRoot(host)
  vi.mocked(getTaskEvaluations).mockResolvedValue([result])
  await render()
  expect(document.querySelector<HTMLTextAreaElement>('#eval-output')?.value).toBe('An unfinished explanation')
})
it('history retry preserves an unsaved answer when browser storage is unavailable', async () => {
  vi.mocked(getTaskEvaluations).mockRejectedValueOnce(new Error('offline'))
  await render()
  const storage = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {throw new Error('quota')})
  try {
    await answer('Keep this answer')
    vi.mocked(getTaskEvaluations).mockResolvedValueOnce([result])
    await click('重试')
    expect(document.querySelector<HTMLTextAreaElement>('#eval-output')?.value).toBe('Keep this answer')
    await click('开始评估')
    const calls = vi.mocked(submitEvaluationAttempt).mock.calls
    expect(calls[calls.length - 1][0].task_version).toBe(2)
  } finally { storage.mockRestore() }
})
it('a restored older result preserves the new active study session for revision', async () => {
  vi.mocked(getTaskEvaluations).mockResolvedValue([{...result, study_session_id:8}])
  await render()
  await click('改一改再评'); await answer('Explain in my new session'); await click('开始评估')
  const calls = vi.mocked(submitEvaluationAttempt).mock.calls
  expect(calls[calls.length - 1][0].study_session_id).toBe(9)
})
it('a restored result never resubmits its already-ended study session', async () => {
  vi.mocked(getTaskEvaluations).mockResolvedValue([{...result, study_session_id:9}])
  await render()
  await click('改一改再评'); await answer('Revise an ended session'); await click('开始评估')
  const calls = vi.mocked(submitEvaluationAttempt).mock.calls
  expect(calls[calls.length - 1][0].study_session_id).toBeUndefined()
})
it('a revised answer uses the returned task version and does not reuse the ended study session', async () => {
  await render(); await answer('First attempt'); await click('开始评估')
  expect(vi.mocked(submitEvaluationAttempt).mock.calls[0][0].study_session_id).toBe(9)
  await click('改一改再评'); await answer('A revised explanation'); await click('开始评估')
  const second=vi.mocked(submitEvaluationAttempt).mock.calls[1][0]
  expect(second.task_version).toBe(2)
  expect(second.study_session_id).toBeUndefined()
  expect(onEvaluated).toHaveBeenLastCalledWith(result,false)
})
