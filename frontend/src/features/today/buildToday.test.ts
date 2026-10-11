import { expect, it } from 'vitest'
import { buildToday, shouldOfferFocusTimer } from './useTodayData'
import type { AgentAction } from '../../services/agentApi'
import type { GoalTaskItem } from '../../services/goalApi'
import type { ReviewTaskItem } from '../../services/reviewApi'

type Dash = Parameters<typeof buildToday>[0]
type Ctx = Parameters<typeof buildToday>[1]

const dash = (patch: Record<string, unknown> = {}) => ({
  today_study_minutes: 0, due_review_count: 0, today_tasks: [],
  today_mission: { kind: 'focus', title: '先做一段专注', reason: '保持节奏', cta: '打开番茄钟', route: '/pomodoro', estimated_minutes: 10, active_recall_prompt: '' },
  ...patch,
}) as unknown as Dash
const ctx = (focus?: Record<string, unknown>) => ({ today_focus: focus ?? null }) as unknown as Ctx
const review = (n: number, type = 'chapter') => Array.from({ length: n }, (_, i) => ({ id: i + 1, item_type: type, chapter_title: `第 ${i + 1} 章` })) as unknown as ReviewTaskItem[]
const task = (id: number, title: string, status = 'pending') => ({ id, goal_id: 1, title, status, chapter_title: null }) as unknown as GoalTaskItem
const drill = { id: 'weakness_drill', title: '针对薄弱点专项练习：极限', reason: '最近三次都在这里出错', route: '/wrong-questions', explainability: { data_signals: [] } } as unknown as AgentAction

it('does not offer a focus timer for creating a goal or other setup steps', () => {
  const setup = { key: 'focus', kind: 'focus' as const, title: '先创建一个当前学习目标', reason: '',
    cta: '创建目标', route: '/goals', cites: [] as number[] }
  expect(shouldOfferFocusTimer(setup)).toBe(false)
  expect(shouldOfferFocusTimer({ ...setup, title: '先上传一份资料', route: '/materials' })).toBe(false)
  expect(shouldOfferFocusTimer({ ...setup, title: '学习 Agent Tool Calling' })).toBe(true)
  expect(shouldOfferFocusTimer({ ...setup, title: '做二十五分钟练习', kind: 'task' })).toBe(true)
  expect(shouldOfferFocusTimer({ ...setup, title: '到期复习', kind: 'review' })).toBe(false)
})

it('suggests reviewing only when something is due, and puts it first', () => {
  const withDue = buildToday(dash(), ctx(), [], review(3), [task(1, '读第二章')], [])
  expect(withDue.candidates.map(c => c.kind)).toEqual(['review', 'task', 'mission'])
  expect(withDue.candidates[0]).toMatchObject({ title: '复习 3 项到期内容', cta: '开始复习', route: '/review' })

  const nothingDue = buildToday(dash(), ctx(), [], [], [task(1, '读第二章')], [])
  expect(nothingDue.candidates.some(c => c.kind === 'review')).toBe(false)
  expect(nothingDue.candidates[0]).toMatchObject({ kind: 'task', title: '读第二章', cta: '去完成' })
})

it('skips what is already done and never offers the same thing twice', () => {
  const result = buildToday(dash(), ctx({ title: '读第二章', reason: '目标的下一步', route: '/goals' }), [drill],
    [], [task(1, '读第二章'), task(2, '整理笔记', 'completed')], [])
  expect(result.candidates.map(c => c.title)).toEqual(['读第二章', '补一补：极限', '先做一段专注'])
})

it('keeps at most three things to switch between', () => {
  const result = buildToday(dash(), ctx({ title: '目标下一步', reason: 'r', route: '/goals' }), [drill],
    review(1, 'question'), [task(1, 'A'), task(2, 'B')], [])
  expect(result.candidates).toHaveLength(3)
  expect(result.candidates[0].title).toBe('复习 1 项到期内容（含 1 道题）')
})

it('calls the day done once something got done and nothing is due or planned, leaving the rest optional', () => {
  const result = buildToday(dash({ today_study_minutes: 25 }), ctx(), [drill], [], [task(1, '读第二章', 'completed')], [])
  expect(result.minimumDone).toBe(true)
  expect(result.candidates).toEqual([])
  expect(result.extras.map(c => c.kind)).toEqual(['drill', 'mission'])
})

it('is not done just because nothing is planned yet', () => {
  const result = buildToday(dash(), ctx(), [], [], [], [])
  expect(result.minimumDone).toBe(false)
  expect(result.candidates.map(c => c.kind)).toEqual(['mission'])
})

it('asks a brand-new learner to bring a first material when there is nothing else', () => {
  const setup = { kind: 'setup', title: '放进第一份资料', reason: '有了资料才能安排复习', cta: '导入资料', route: '/materials', estimated_minutes: 5, active_recall_prompt: '' }
  const result = buildToday(dash({ today_mission: setup }), ctx(), [], [], [], [])
  expect(result.candidates).toEqual([])
  expect(result.setup?.title).toBe('放进第一份资料')
})

it('never follows an external route from the server', () => {
  const unsafe = { ...drill, route: '//evil.example/x' } as unknown as AgentAction
  const result = buildToday(dash({ today_mission: undefined }), ctx(), [unsafe], [], [], [])
  expect(result.candidates[0].route).toBe('/wrong-questions')
})
