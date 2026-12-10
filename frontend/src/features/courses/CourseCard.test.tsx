import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { CourseItem, NextAction } from '../../services/courseApi'
import { CourseCard } from './CourseCard'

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

const action: NextAction = {
  kind: 'lesson',
  title: '继续第 4 章 印刷工艺',
  subtitle: '预计 25 分钟 · 进度 3/21',
  target: '/materials/9',
  reason: '上次学到一半',
}

let root: Root
let host: HTMLDivElement

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
})

describe('CourseCard', () => {
  it('renders progress and the continue lesson button, then invokes the callback', async () => {
    const onContinue = vi.fn()
    await act(async () => {
      root.render(
        <MemoryRouter>
          <CourseCard course={course} nextAction={action} onContinue={onContinue} />
        </MemoryRouter>,
      )
    })

    expect(host.textContent).toContain('SMT 核心工艺解析')
    expect(host.textContent).toContain('SMT核心工艺解析与案例分析.pdf')
    expect(host.textContent).toContain('第 3/21 章')
    expect(host.textContent).toContain('第 4 章 印刷工艺')
    expect(host.textContent).toContain('继续学 · 25 分钟')
    expect(host.querySelector('[role="progressbar"]')?.getAttribute('aria-valuenow')).toBe('14')

    const button = [...host.querySelectorAll('button')]
      .find(node => node.textContent?.includes('继续学'))!
    await act(async () => { button.click() })
    expect(onContinue).toHaveBeenCalledTimes(1)
  })

  it('falls back to a start label for a course without chapters', async () => {
    await act(async () => {
      root.render(
        <MemoryRouter>
          <CourseCard
            course={{
              ...course,
              progress: { done: 0, total: 0, percent: 0 },
              current_chapter: null,
              next_chapter: null,
            }}
            onContinue={() => {}}
          />
        </MemoryRouter>,
      )
    })

    expect(host.textContent).toContain('暂无章节')
    expect(host.textContent).toContain('开始学习')
  })
})
