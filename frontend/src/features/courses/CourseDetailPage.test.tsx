import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { CourseItem } from '../../services/courseApi'
import type { GoalTaskItem } from '../../services/goalApi'
import { CourseDetailPage } from './CourseDetailPage'
import { getCourseHealth, getCourses, repairCourseCurriculum } from '../../services/courseApi'
import { listGoalTasks } from '../../services/goalApi'
import { getTaskEvaluations } from '../../services/learningApi'

vi.mock('../../app/shell/shellStore', () => ({ usePageChrome: () => undefined }))
vi.mock('../../services/courseApi', () => ({
  getCourses: vi.fn(),
  getCourseHealth: vi.fn(),
  repairCourseCurriculum: vi.fn(),
  generateCourseOutcomes: vi.fn(),
}))
vi.mock('../../services/goalApi', () => ({ listGoalTasks: vi.fn() }))
vi.mock('../../services/learningApi', () => ({ getTaskEvaluations: vi.fn() }))
vi.mock('../roadmap/RoadmapPage', () => ({
  RoadmapPage: ({ embedded, goalId }: { embedded?: boolean; goalId?: number }) => (
    <div data-testid="roadmap-embed" data-embedded={String(embedded)} data-goal={String(goalId)} />
  ),
}))
vi.mock('../plans/PlansPage', () => ({
  PlansPage: ({ embedded }: { embedded?: boolean }) => (
    <div data-testid="plan-embed" data-embedded={String(embedded)} />
  ),
}))

const course: CourseItem = {
  goal_id: 12,
  title: 'SMT 核心工艺解析',
  material_id: 9,
  material_title: 'SMT核心工艺解析与案例分析.pdf',
  status: 'active',
  progress: { done: 3, total: 21, percent: 14 },
  current_chapter: { id: 101, title: '第 4 章 印刷工艺', page_start: null },
  next_chapter: { id: 101, title: '第 4 章 印刷工艺', est_minutes: 25 },
  today_task_count: 2,
  deadline: '2027-01-20',
}

function task(partial: Partial<GoalTaskItem> & { id: number; title: string }): GoalTaskItem {
  return { goal_id: 12, status: 'pending', ...partial }
}

const health = {
  goal_id: 12,
  material_id: 9,
  status: 'ok' as const,
  repairable: false,
  issues: [],
  metrics: {
    top_level_lessons: 12, all_chapter_rows: 12, content_chars: 48000,
    min_chars: 3200, median_chars: 4000, max_chars: 5600,
    oversized: 0, empty: 0, misparented: 0, mixed: 0,
    pack_ready: 12, pack_coverage: 1,
  },
  has_outcomes: true,
  outcomes: [],
}

const tasks: GoalTaskItem[] = [
  task({ id: 101, title: '精读第 4 章', chapter_id: 101, chapter_title: '第 4 章 印刷工艺', status: 'in_progress' }),
  task({ id: 100, title: '整理印刷工序笔记', status: 'pending' }),
  task({ id: 5, title: '已完成任务 5', status: 'completed' }),
  task({ id: 4, title: '已完成任务 4', status: 'completed' }),
  task({ id: 3, title: '已完成任务 3', status: 'completed' }),
  task({ id: 2, title: '已完成任务 2', status: 'completed' }),
  task({ id: 1, title: '已完成任务 1', status: 'completed', pilot_gate: true }),
]

let root: Root
let host: HTMLDivElement
let client: QueryClient

function LocationProbe() {
  const loc = useLocation()
  return <div data-testid="loc" data-pathname={loc.pathname} data-search={loc.search} />
}

async function flush() {
  for (let i = 0; i < 4; i++) {
    await act(async () => {
      await new Promise(resolve => setTimeout(resolve, 0))
    })
  }
}

async function renderAt(entry: string) {
  await act(async () => {
    root.render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={[entry]}>
          <Routes>
            <Route path="/courses/:goalId" element={<><CourseDetailPage /><LocationProbe /></>} />
            <Route path="/courses" element={<div data-testid="courses-list" />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    )
  })
  await flush()
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.mocked(getCourses).mockReset()
  vi.mocked(getCourseHealth).mockReset()
  vi.mocked(repairCourseCurriculum).mockReset()
  vi.mocked(listGoalTasks).mockReset()
  vi.mocked(getTaskEvaluations).mockReset()
  vi.mocked(getCourseHealth).mockResolvedValue(health)
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  client.clear()
})

describe('CourseDetailPage', () => {
  it('renders the course header, four tabs and the learn tab with lesson links only for chapter tasks', async () => {
    vi.mocked(getCourses).mockResolvedValue({ courses: [course], primary_goal_id: 12 })
    vi.mocked(listGoalTasks).mockResolvedValue(tasks)

    await renderAt('/courses/12')

    expect(host.querySelector('h1')?.textContent).toBe('SMT 核心工艺解析')
    expect(host.textContent).toContain('已学 3/21 章')
    const tabs = Array.from(host.querySelectorAll('[role="tab"]')).map(el => el.textContent)
    expect(tabs).toEqual(['学习', '路线', '计划', '评估'])
    expect(host.querySelector('#course-tab-learn')?.getAttribute('aria-selected')).toBe('true')

    // 有 chapter_id 的任务给到课时页链接；没有 chapter_id 的任务不产生死链
    const links = Array.from(host.querySelectorAll('a')).map(a => a.getAttribute('href'))
    expect(links).toContain('/lesson/12/101')
    expect(links.filter(href => href?.startsWith('/lesson/'))).toHaveLength(1)
    const lessonLink = host.querySelector('a[href="/lesson/12/101"]')
    expect(lessonLink?.getAttribute('aria-label')).toContain('去学这一讲')
    expect(lessonLink?.closest('li')?.textContent).toContain('精读第 4 章')
    expect(host.textContent).toContain('整理印刷工序笔记')
  })

  it('switches to roadmap/plan tabs via URL and embeds the pages', async () => {
    vi.mocked(getCourses).mockResolvedValue({ courses: [course], primary_goal_id: 12 })
    vi.mocked(listGoalTasks).mockResolvedValue(tasks)

    await renderAt('/courses/12')

    await act(async () => { (host.querySelector('#course-tab-roadmap') as HTMLButtonElement).click() })
    await flush()
    expect(host.querySelector('[data-testid="loc"]')?.getAttribute('data-search')).toContain('tab=roadmap')
    const roadmap = host.querySelector('[data-testid="roadmap-embed"]')
    expect(roadmap?.getAttribute('data-embedded')).toBe('true')
    expect(roadmap?.getAttribute('data-goal')).toBe('12')

    await act(async () => { (host.querySelector('#course-tab-plan') as HTMLButtonElement).click() })
    await flush()
    expect(host.querySelector('[data-testid="loc"]')?.getAttribute('data-search')).toContain('tab=plan')
    expect(host.querySelector('[data-testid="plan-embed"]')?.getAttribute('data-embedded')).toBe('true')
  })

  it('evaluation tab only queries the 3 most recent completed tasks and shows their latest score', async () => {
    vi.mocked(getCourses).mockResolvedValue({ courses: [course], primary_goal_id: 12 })
    vi.mocked(listGoalTasks).mockResolvedValue(tasks)
    vi.mocked(getTaskEvaluations).mockResolvedValue([{
      task_id: 5, task_title: '已完成任务 5', score: 88, passed: true, verdict: '复述清晰',
      strengths: [], gaps: [], next_actions: [], created_at: '2026-12-18T10:00:00Z',
    }])

    await renderAt('/courses/12?tab=eval')

    expect(vi.mocked(getTaskEvaluations)).toHaveBeenCalledTimes(3)
    expect(vi.mocked(getTaskEvaluations).mock.calls.map(call => call[0]).sort()).toEqual([3, 4, 5])
    expect(host.textContent).toContain('已完成任务')
    expect(host.textContent).toContain('试点关卡任务')
    expect(host.textContent).toContain('88 分 · 通过')
  })

  it('shows course outcomes and a blocking health issue, then repairs the curriculum', async () => {
    vi.mocked(getCourses).mockResolvedValue({ courses: [course], primary_goal_id: 12 })
    vi.mocked(listGoalTasks).mockResolvedValue(tasks)
    vi.mocked(getCourseHealth).mockResolvedValue({
      ...health,
      status: 'block',
      repairable: true,
      issues: [{ code: 'oversized', severity: 'block', count: 2, message: '2 节超过 6000 字' }],
      outcomes: [{ text: '能解释印刷工艺的关键参数', lesson_ids: [101, 102] }],
    })
    vi.mocked(repairCourseCurriculum).mockResolvedValue({
      goal_id: 12,
      changed: true,
      lessons: { count: 8, reused_rows: 8, created_rows: 0, min_chars: 3200, max_chars: 5600, short_source_lessons: [] },
    })

    await renderAt('/courses/12?tab=eval')

    expect(host.textContent).toContain('能解释印刷工艺的关键参数')
    expect(host.textContent?.split('SMT 核心工艺解析').length).toBe(2)
    expect(host.textContent).toContain('对应 2 个课时')
    expect(host.textContent).toContain('2 节超过 6000 字')
    expect(host.textContent).toContain('需整理')

    const repairButton = Array.from(host.querySelectorAll('button')).find(btn => btn.textContent?.includes('整理课程结构'))
    expect(repairButton).toBeTruthy()
    await act(async () => { (repairButton as HTMLButtonElement).click() })
    await flush()

    expect(vi.mocked(repairCourseCurriculum)).toHaveBeenCalledWith(12)
    expect(host.textContent).toContain('已整理为 8 节')
  })

  it('shows a friendly notice when the course does not exist', async () => {
    vi.mocked(getCourses).mockResolvedValue({ courses: [course], primary_goal_id: 12 })

    await renderAt('/courses/999')

    expect(host.textContent).toContain('没有找到这门课程')
    expect(host.querySelector('a[href="/courses"]')).not.toBeNull()
  })

  it('renders a lesson title only once when chapter_title equals title', async () => {
    vi.mocked(getCourses).mockResolvedValue({ courses: [course], primary_goal_id: 12 })
    vi.mocked(listGoalTasks).mockResolvedValue([
      task({ id: 201, title: '第 1 章 概述', chapter_title: '第 1 章 概述', chapter_id: 201 }),
    ])

    await renderAt('/courses/12')

    expect(host.textContent?.split('第 1 章 概述').length).toBe(2)
  })

  it('does not repeat the lesson title when chapter_title is a prefix of title', async () => {
    vi.mocked(getCourses).mockResolvedValue({ courses: [course], primary_goal_id: 12 })
    vi.mocked(listGoalTasks).mockResolvedValue([
      task({ id: 202, title: '第 6 章 复习与总结', chapter_title: '第 6 章', chapter_id: 202 }),
    ])

    await renderAt('/courses/12')

    expect(host.textContent?.split('第 6 章').length).toBe(2)
  })

  it('shows the learned chapter count in the header meta', async () => {
    vi.mocked(getCourses).mockResolvedValue({
      courses: [{ ...course, progress: { done: 0, total: 6, percent: 0 } }],
      primary_goal_id: 12,
    })
    vi.mocked(listGoalTasks).mockResolvedValue([])

    await renderAt('/courses/12')

    expect(host.textContent).toContain('已学 0/6 章')
  })
})
