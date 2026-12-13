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
import { getTaskEvaluations, requestOutputFeedback, type OutputEvalResult } from '../../services/learningApi'
import { getGoalTask, updateGoalTask } from '../../services/goalApi'
import { notifyTaskCompleted } from '../../services/dailyFeedbackApi'
import { adoptServerTask } from '../../sync/adoptServerTask'
import { submitEvaluationAttempt } from './evalAttempt'
vi.mock('../../services/learningApi', () => ({getTaskEvaluations:vi.fn(), requestOutputFeedback:vi.fn()}))
vi.mock('../../services/goalApi', () => ({getGoalTask:vi.fn(), updateGoalTask:vi.fn()}))
vi.mock('./evalAttempt', () => ({submitEvaluationAttempt:vi.fn()}))
vi.mock('../../sync/adoptServerTask', () => ({adoptServerTask:vi.fn().mockResolvedValue(true)}))
vi.mock('../../sync/SyncEngine', () => ({syncEngine:{syncAll:vi.fn()}}))
vi.mock('../../services/dailyFeedbackApi', () => ({notifyTaskCompleted:vi.fn()}))
const task = {_serverId:3, _serverVersion:1, _localId:'task-3', title:'Explain indexes', chapter_id:11} as OfflineGoalTaskItem
const serverTask = {id:3, goal_id:5, title:task.title, status:'pending', sync_version:1, output_policy:'manual' as const}
const result: OutputEvalResult = {evaluation_id:8, task_id:3, task_title:task.title, score:72,
  verdict:'需改进', passed:false, output_text:'My first answer', rubric:'Accuracy', grounding:'chapter_text',
  strengths:['Clear'], gaps:['Selectivity'], next_actions:['Try another example'],
  task:{id:3, sync_version:2} as OutputEvalResult['task'],
  comparison:{comparable:true, reason:null, changes:[{concept_id:1,name:'Indexes',before:'wrong',after:'partial',change:'improved'}]}}
const saved: OutputEvalResult = {evaluation_id:9, attempt_id:'first', task_id:3, task_title:task.title,
  score:null, passed:null, verdict:null, feedback_status:'unscored', output_text:'Original answer', study_session_id:9,
  strengths:[], gaps:[], next_actions:[], task_completed_now:true, output_policy:'submit',
  task:{id:3, sync_version:2, status:'completed'}}
let root: Root
let host: HTMLDivElement
const onEvaluated=vi.fn()
beforeEach(() => {
  localStorage.clear(); setApiSessionUser(7); useLocaleStore.getState().setLocale('zh-CN')
  useAuthStore.setState({user:{id:7} as never})
  vi.mocked(getTaskEvaluations).mockResolvedValue([])
  vi.mocked(getGoalTask).mockResolvedValue(serverTask)
  vi.mocked(submitEvaluationAttempt).mockResolvedValue(result)
  host=document.createElement('div'); document.body.append(host); root=createRoot(host)
})
afterEach(() => {
  act(() => root.unmount()); host.remove()
  vi.clearAllMocks(); useAuthStore.setState({user:null}); setApiSessionUser(null)
})
async function render() {
  await act(async () => root.render(<MemoryRouter><EvalDialog open onOpenChange={() => {}}
    task={task} studySessionId={9} onEvaluated={onEvaluated} onSkip={() => {}} /></MemoryRouter>))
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
it('restores saved server feedback and shows factual change without a mastery percentage', async () => {
  vi.mocked(getTaskEvaluations).mockResolvedValue([result])
  await render()
  expect(document.body.textContent).toContain('与上次作答相比')
  expect(document.body.textContent).toContain('Selectivity')
  expect(document.body.textContent).toContain('本次反馈已保存')
  expect(document.querySelector('[data-feedback-comparison]')?.textContent).not.toContain('%')
  expect(onEvaluated).not.toHaveBeenCalled()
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
    await click('提交并讲评')
    const calls = vi.mocked(submitEvaluationAttempt).mock.calls
    expect(calls[calls.length - 1][0].task_version).toBe(2)
  } finally { storage.mockRestore() }
})
it('a restored older result preserves the new active study session for revision', async () => {
  vi.mocked(getTaskEvaluations).mockResolvedValue([{...result, study_session_id:8}])
  await render()
  await click('改一改再评'); await answer('Explain in my new session'); await click('提交并讲评')
  const calls = vi.mocked(submitEvaluationAttempt).mock.calls
  expect(calls[calls.length - 1][0].study_session_id).toBe(9)
})
it('a restored result never resubmits its already-ended study session', async () => {
  vi.mocked(getTaskEvaluations).mockResolvedValue([{...result, study_session_id:9}])
  await render()
  await click('改一改再评'); await answer('Revise an ended session'); await click('提交并讲评')
  const calls = vi.mocked(submitEvaluationAttempt).mock.calls
  expect(calls[calls.length - 1][0].study_session_id).toBeUndefined()
})
it('a revised answer uses the returned task version and does not reuse the ended study session', async () => {
  await render(); await answer('First attempt'); await click('提交并讲评')
  expect(vi.mocked(submitEvaluationAttempt).mock.calls[0][0].study_session_id).toBe(9)
  await click('改一改再评'); await answer('A revised explanation'); await click('提交并讲评')
  const second=vi.mocked(submitEvaluationAttempt).mock.calls[1][0]
  expect(second.task_version).toBe(2)
  expect(second.study_session_id).toBeUndefined()
  expect(onEvaluated).toHaveBeenLastCalledWith(result,false)
})

it('shows a durable completion before feedback; a 503 can retry coaching alone, even at 79', async () => {
  vi.mocked(getGoalTask).mockResolvedValue({...serverTask,output_policy:'submit'})
  vi.mocked(submitEvaluationAttempt).mockResolvedValue(saved)
  let reject!: (reason:Error)=>void
  vi.mocked(requestOutputFeedback).mockImplementationOnce(()=>new Promise((_,fail)=>{ reject=fail }))
    .mockResolvedValueOnce({...saved,score:79,verdict:'需改进',feedback_status:'reviewed'})
  await render(); await answer('Original answer'); await click('提交并完成')
  expect(vi.mocked(submitEvaluationAttempt).mock.calls[0][0]).not.toHaveProperty('mark_task_completed')
  expect(document.body.textContent).toContain('任务已完成，正在讲评')
  expect(document.body.textContent).not.toContain('跳过评估')
  expect(document.body.textContent).not.toContain('/ 100')
  expect(onEvaluated).toHaveBeenCalledWith(saved,true)
  await act(async()=>reject(new Error('503')))
  expect(document.body.textContent).toContain('任务已完成，讲评暂不可用')
  expect(document.body.textContent).toContain('Original answer')
  await click('重试讲评')
  expect(requestOutputFeedback).toHaveBeenNthCalledWith(2,'first')
  expect(submitEvaluationAttempt).toHaveBeenCalledOnce()
  expect(notifyTaskCompleted).toHaveBeenCalledOnce()
  expect(adoptServerTask).toHaveBeenCalledOnce()
  expect(document.body.textContent).toContain('79')
  expect(document.body.textContent).toContain('已完成')
  expect(document.body.textContent).not.toContain('标记任务完成')
})

it('keeps the draft and never claims success on rejection, ambiguous timeout or oversized input', async()=>{
  vi.mocked(submitEvaluationAttempt).mockRejectedValueOnce(new Error('timeout'))
  await render(); await answer('A'.repeat(5001)); await click('提交并讲评')
  expect(document.body.textContent).toContain('5000')
  expect(submitEvaluationAttempt).not.toHaveBeenCalled()
  await answer('Keep my answer'); await click('提交并讲评')
  expect(document.body.textContent).toContain('提交尚未确认')
  expect(document.querySelector<HTMLTextAreaElement>('#eval-output')?.value).toBe('Keep my answer')
  expect(requestOutputFeedback).not.toHaveBeenCalled()
  expect(onEvaluated).not.toHaveBeenCalled()
  expect(notifyTaskCompleted).not.toHaveBeenCalled()
})

it('offers an explicit manual finish on an unknown task even after high feedback', async()=>{
  vi.mocked(submitEvaluationAttempt).mockResolvedValue({...result, score:99, passed:true,
    task:{id:3,status:'pending',sync_version:2},output_policy:'manual'})
  vi.mocked(updateGoalTask).mockResolvedValue({...serverTask, status:'completed', sync_version:3})
  await render(); await answer('Unknown task'); await click('提交并讲评')
  expect(notifyTaskCompleted).not.toHaveBeenCalled()
  expect(onEvaluated).toHaveBeenCalledWith(expect.objectContaining({score:99}),false)
  expect(document.body.textContent).not.toContain('跳过评估')
  await click('标记任务完成')
  expect(updateGoalTask).toHaveBeenCalledWith(3,{status:'completed'},2)
  expect(onEvaluated).toHaveBeenLastCalledWith(expect.objectContaining({score:99}),true)
  expect(document.body.textContent).toContain('已完成')
})

it('recovers the exact lost receipt on reopen and never overwrites revised text with late feedback',async()=>{
  localStorage.setItem('mnemox.eval-attempt:7:3',JSON.stringify({flow:'submission',id:'first',done:false,
    body:{task_id:3,output_text:'Original answer',rubric:'Accuracy',study_session_id:9}}))
  vi.mocked(getTaskEvaluations).mockResolvedValue([saved])
  let resolve!: (value:OutputEvalResult)=>void
  vi.mocked(requestOutputFeedback).mockImplementationOnce(()=>new Promise(done=>{ resolve=done }))
  await render()
  expect(document.body.textContent).toContain('任务已完成，未评分')
  await click('重试讲评'); await click('改一改再评'); await answer('Newer answer')
  await act(async()=>resolve({...saved,score:99,verdict:'通过'}))
  expect(document.querySelector<HTMLTextAreaElement>('#eval-output')?.value).toBe('Newer answer')
  expect(submitEvaluationAttempt).not.toHaveBeenCalled()
  expect(notifyTaskCompleted).not.toHaveBeenCalled()
})

it('only replays the old session for a lost receipt and uses the new session for a revision', async()=>{
  localStorage.setItem('mnemox.eval-attempt:7:3',JSON.stringify({flow:'submission',id:'first',done:false,
    body:{task_id:3,output_text:'Original answer',rubric:'Accuracy',study_session_id:8}}))
  vi.mocked(getTaskEvaluations).mockResolvedValue([{...saved,study_session_id:8}])
  await render()
  await click('改一改再评'); await answer('New draft'); await click('提交并讲评')
  expect(vi.mocked(submitEvaluationAttempt).mock.calls[0][0].study_session_id).toBe(9)
})

it('keeps the newer policy when task details arrive after the history response', async()=>{
  let resolve!: (value:typeof serverTask)=>void
  vi.mocked(getGoalTask).mockImplementationOnce(()=>new Promise(done=>{ resolve=done }))
  vi.mocked(getTaskEvaluations).mockResolvedValue([{...saved,output_policy:'verification',
    task:{id:3,status:'pending',sync_version:3}}])
  await render()
  await act(async()=>resolve(serverTask))
  expect(document.body.textContent).not.toContain('标记任务完成')
  await click('改一改再评')
  expect(document.body.textContent).not.toContain('跳过评估')
})

it('does not rewind a manual completion when its in-flight feedback returns an older state', async()=>{
  const pending = {...saved, task_completed_now:false, output_policy:'manual' as const, task:{id:3,status:'pending',sync_version:2}}
  vi.mocked(submitEvaluationAttempt).mockResolvedValue(pending)
  vi.mocked(updateGoalTask).mockResolvedValue({...serverTask,status:'completed',sync_version:3})
  let resolve!: (value:OutputEvalResult)=>void
  vi.mocked(requestOutputFeedback).mockImplementationOnce(()=>new Promise(done=>{ resolve=done }))
  await render(); await answer('Keep this version'); await click('提交并讲评'); await click('标记任务完成')
  await act(async()=>resolve({...pending,score:0,verdict:'需改进',feedback_status:'reviewed'}))
  expect(document.body.textContent).toContain('本次反馈已保存')
  expect(document.body.textContent).toContain('已完成')
  expect(document.body.textContent).not.toContain('标记任务完成')
  expect(document.querySelector('[data-feedback="result"] strong')?.textContent).toBe('0')
})
