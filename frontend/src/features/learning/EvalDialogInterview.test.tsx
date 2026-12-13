import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { Simulate } from 'react-dom/test-utils'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useAuthStore } from '../../stores/authStore'
import { setApiSessionUser } from '../../services/sessionScope'
import { useLocaleStore } from '../../i18n'
import { getTaskEvaluations, requestOutputFeedback, type OutputEvalResult } from '../../services/learningApi'
import { getGoalTask } from '../../services/goalApi'
import { submitEvaluationAttempt } from './evalAttempt'
import { notifyTaskCompleted } from '../../services/dailyFeedbackApi'
import { EvalDialog } from './EvalDialog'
import type { OfflineGoalTaskItem } from '../../hooks/useOfflineGoalTasks'

vi.mock('../../services/learningApi', () => ({ getTaskEvaluations: vi.fn(), requestOutputFeedback:vi.fn(), getTaskInterviewAttempts: vi.fn().mockResolvedValue([]), confirmInterviewRemediation: vi.fn() }))
vi.mock('../../services/goalApi', () => ({ getGoalTask: vi.fn() }))
vi.mock('./evalAttempt', () => ({ submitEvaluationAttempt: vi.fn() }))
vi.mock('../../sync/adoptServerTask', () => ({ adoptServerTask: vi.fn().mockResolvedValue(true) }))
vi.mock('../../sync/SyncEngine', () => ({ syncEngine: { syncAll: vi.fn() } }))
vi.mock('../../services/dailyFeedbackApi', () => ({ notifyTaskCompleted: vi.fn() }))

let root: Root
let host: HTMLDivElement
const onEvaluated = vi.fn()
const task = {
  _serverId: 46, _serverVersion: 1, _localId: 'route-task-46',
  title: 'A03 · FastAPI 请求链', chapter_id: null,
} as OfflineGoalTaskItem

beforeEach(() => {
  localStorage.clear(); setApiSessionUser(7)
  useLocaleStore.getState().setLocale('zh-CN')
  useAuthStore.setState({ user: { id: 7 } as never })
  vi.mocked(getGoalTask).mockResolvedValue({
    id: 46, goal_id: 2, title: task.title, status: 'in_progress',
    roadmap_node_key: 'v2_A03', planner_origin: 'roadmap', output_policy:'verification',
  })
  vi.mocked(getTaskEvaluations).mockResolvedValue([])
  vi.mocked(submitEvaluationAttempt).mockImplementation(async body => {
    const saved: OutputEvalResult = {
      evaluation_id:12, attempt_id:'oral-attempt', task_id:body.task_id, task_title:task.title,
      score:null, passed:null, verdict:null, output_text:body.output_text, rubric:body.rubric,
      strengths:[], gaps:[], next_actions:[], feedback_status:'unscored', output_policy:'verification',
      task:{id:46,status:'in_progress',sync_version:1},
    }
    vi.mocked(requestOutputFeedback).mockResolvedValue({...saved, score:93, verdict:'通过',
      feedback_status:'reviewed', strengths:['解释清楚'], next_actions:['独立写代码']})
    return saved
  })
  host = document.createElement('div')
  document.body.appendChild(host); root = createRoot(host)
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove(); vi.clearAllMocks()
  useAuthStore.setState({ user: null }); setApiSessionUser(null)
})

async function render() {
  await act(async () => root.render(<MemoryRouter><EvalDialog open task={task} onOpenChange={() => {}}
    onEvaluated={onEvaluated} onSkip={() => {}} studySessionId={9}/></MemoryRouter>))
}
async function click(label: string) {
  const button = Array.from(document.querySelectorAll('button')).find(el => el.textContent?.trim() === label)
  expect(button).toBeTruthy()
  await act(async () => button!.click())
}
async function answer(selector: string, value: string) {
  const el = document.querySelector<HTMLTextAreaElement>(selector)!
  expect(el).toBeTruthy()
  await act(async () => { el.value = value; Simulate.change(el) })
}

it('checks the actual route node with an unseen follow-up, stores assessment but never completes L3 task', async () => {
  await render()
  expect(document.body.textContent).toContain('FastAPI')
  expect(document.body.textContent).toContain('面试追问检测')
  expect(document.body.textContent).not.toContain('变化场景 / 追问')
  await answer('#interview-primary-answer', 'Depends 提供依赖缓存并在请求链里注入服务，路由负责 HTTP 入参与状态码。')
  await click('已答主问题，查看情景追问')
  expect(document.body.textContent).toContain('变化场景 / 追问')
  await answer('#interview-followup-answer', '400/422 表示参数错误；401/403 权限失败；网关超时分层处理。')
  await click('提交检测')
  const body = vi.mocked(submitEvaluationAttempt).mock.calls[0][0]
  expect(body).not.toHaveProperty('mark_task_completed')
  expect(body.expected_policy).toBe('verification')
  expect(body.rubric).toContain('无代码、独立测试及复测证据')
  expect(body.output_text).toContain('【情景追问】')
  expect(onEvaluated).toHaveBeenCalledWith(expect.objectContaining({ score: null }), false)
  expect(requestOutputFeedback).toHaveBeenCalledWith('oral-attempt')
  expect(notifyTaskCompleted).not.toHaveBeenCalled()
  expect(document.body.textContent).toContain('任务和工程能力尚未验收')
  expect(document.body.textContent).not.toContain('标记任务完成')
  expect(document.body.textContent).not.toContain('跳过评估')
})
