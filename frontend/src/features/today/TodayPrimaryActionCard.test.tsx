import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, expect, it } from 'vitest'
import { TodayPrimaryActionCard } from './TodayPrimaryActionCard'
import type { TodayPrimaryActionResponse } from '../../services/todayApi'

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

it('scopes due review wording to the current course in the basis panel', async () => {
  const data: TodayPrimaryActionResponse = {
    primary_action: {
      kind: 'first_material',
      badge: '今日重点',
      title: '继续学习第 3 章 索引',
      handoff: '上次学到 B+ 树页分裂',
      cta: '继续学习',
      route: '/lesson/1/11',
      estimated_minutes: 25,
    },
    counts: { due_retests: 0, due_reviews: 6, due_anki: 3, total_due: 9 },
    reason: '按当前课程进度推荐',
  }
  await act(async () => {
    root.render(
      <MemoryRouter>
        <TodayPrimaryActionCard data={data} loading={false} />
      </MemoryRouter>,
    )
  })
  const basis = [...host.querySelectorAll('button')].find(btn => btn.textContent?.includes('查看依据'))!
  await act(async () => basis.click())
  expect(host.textContent).toContain('当前课程有 9 项待复习')
})

it('opens select_retest_question at the original evaluation, not the answer-only route', async () => {
  function Destination() {
    const { pathname, search } = useLocation()
    return <output>{pathname + search}</output>
  }
  const data: TodayPrimaryActionResponse = {
    primary_action: {
      kind: 'next_roadmap_step', badge: '复测', title: '选择复测题目', handoff: '缺少题源',
      cta: '选择复测题', route: '/practice/11?evaluation=7', estimated_minutes: 5,
      meta: { action_kind: 'select_retest_question', retest_id: 4, task_id: 11, goal_id: 42 },
    },
    counts: { due_retests: 0, due_reviews: 0, due_anki: 0, total_due: 0 },
  }
  await act(async () => root.render(<MemoryRouter initialEntries={['/today']}>
    <TodayPrimaryActionCard data={data} loading={false} /><Destination />
  </MemoryRouter>))
  await act(async () => [...host.querySelectorAll('button')].find(b => b.textContent?.includes('选择复测题'))!.click())
  expect(host.querySelector('output')?.textContent).toBe('/practice/11?evaluation=7')
})

it('renders nothing when no primary action exists', async () => {
  await act(async () => {
    root.render(
      <MemoryRouter>
        <TodayPrimaryActionCard data={{ primary_action: undefined as never, counts: { due_retests: 0, due_reviews: 0, due_anki: 0, total_due: 0 } }} loading={false} />
      </MemoryRouter>,
    )
  })
  expect(host.textContent).toBe('')
})
