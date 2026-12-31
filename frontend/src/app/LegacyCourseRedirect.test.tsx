import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { CourseItem } from '../services/courseApi'
import { LegacyCourseRedirect } from './LegacyCourseRedirect'
import { getCourses } from '../services/courseApi'

vi.mock('../services/courseApi', () => ({ getCourses: vi.fn() }))

const course: CourseItem = {
  goal_id: 12,
  title: 'SMT 核心工艺解析',
  material_id: 9,
  material_title: 'SMT核心工艺解析与案例分析.pdf',
  status: 'active',
  progress: { done: 3, total: 21, percent: 14 },
  next_chapter: { id: 101, title: '第 4 章 印刷工艺', est_minutes: 25 },
  today_task_count: 2,
}

let root: Root
let host: HTMLDivElement
let client: QueryClient

function Probe() {
  const loc = useLocation()
  return <div data-testid="loc" data-pathname={loc.pathname} data-search={loc.search} />
}

async function renderRoute(entry: string, tab: 'learn' | 'plan' | 'roadmap') {
  await act(async () => {
    root.render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={[entry]}>
          <Routes>
            <Route path="/goals" element={<LegacyCourseRedirect tab="learn" />} />
            <Route path="/plans" element={<LegacyCourseRedirect tab="plan" />} />
            <Route path="/roadmap" element={<LegacyCourseRedirect tab={tab} />} />
            <Route path="/courses" element={<div data-testid="list" />} />
            <Route path="/courses/:goalId" element={<div data-testid="detail" />} />
          </Routes>
          <Probe />
        </MemoryRouter>
      </QueryClientProvider>,
    )
  })
  for (let i = 0; i < 4; i++) {
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
  }
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.mocked(getCourses).mockReset()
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

describe('LegacyCourseRedirect', () => {
  it('sends /roadmap deep links to the primary course detail roadmap tab and keeps draft', async () => {
    vi.mocked(getCourses).mockResolvedValue({ courses: [course], primary_goal_id: 12 })

    await renderRoute('/roadmap?draft=9', 'roadmap')

    const loc = host.querySelector('[data-testid="loc"]')
    expect(loc?.getAttribute('data-pathname')).toBe('/courses/12')
    expect(loc?.getAttribute('data-search')).toContain('tab=roadmap')
    expect(loc?.getAttribute('data-search')).toContain('draft=9')
  })

  it('maps the legacy materials mastery link to rm=materials', async () => {
    vi.mocked(getCourses).mockResolvedValue({ courses: [course], primary_goal_id: 12 })

    await renderRoute('/roadmap?tab=materials', 'roadmap')

    const loc = host.querySelector('[data-testid="loc"]')
    expect(loc?.getAttribute('data-pathname')).toBe('/courses/12')
    expect(loc?.getAttribute('data-search')).toContain('tab=roadmap')
    expect(loc?.getAttribute('data-search')).toContain('rm=materials')
  })

  it('uses the requested goal when present and falls back to the courses list when empty', async () => {
    const second: CourseItem = { ...course, goal_id: 15, title: '第二门课' }
    vi.mocked(getCourses).mockResolvedValue({ courses: [course, second], primary_goal_id: 12 })

    await renderRoute('/goals?goal=15', 'roadmap')

    expect(host.querySelector('[data-testid="loc"]')?.getAttribute('data-pathname')).toBe('/courses/15')
    expect(host.querySelector('[data-testid="loc"]')?.getAttribute('data-search')).not.toContain('goal=15')
  })

  it('falls back to /courses when there is no course at all', async () => {
    vi.mocked(getCourses).mockResolvedValue({ courses: [] })

    await renderRoute('/plans', 'roadmap')

    expect(host.querySelector('[data-testid="loc"]')?.getAttribute('data-pathname')).toBe('/courses')
  })
})
