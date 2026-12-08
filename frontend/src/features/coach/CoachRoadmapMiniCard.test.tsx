import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { createMemoryRouter, RouterProvider } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { LearningRoadmap } from '../../services/learningRoadmapApi'

const api = vi.hoisted(() => ({
  getLearningRoadmap: vi.fn(),
}))

vi.mock('../../services/learningRoadmapApi', async original => ({
  ...(await original<object>()),
  getLearningRoadmap: api.getLearningRoadmap,
}))

import { CoachRoadmapMiniCard } from './CoachRoadmapMiniCard'

const sampleRoadmap: LearningRoadmap = {
  read_only: true,
  template_version: 'v1',
  generated_at: '2026-12-08T00:00:00Z',
  direction: {
    key: 'ai_application',
    title: 'AI 应用开发路线',
    kind: 'curated_pilot',
    is_preview: false,
    reason: '目标匹配',
  },
  goal: { id: 1, title: 'Agent 工程实战' },
  goal_options: [],
  summary: {
    required_total: 3,
    mastered: 1,
    with_direct_evidence: 1,
    current_stage_key: 'stage-1',
    next_node_key: 'n2',
    mastered_definition: '',
    progress_denominator: 'required',
  },
  limitations: [],
  stages: [
    {
      key: 'stage-1',
      title: '阶段一 · 基础机制',
      objective: '',
      exit_criteria: '',
      status: 'learning',
      nodes: [
        {
          key: 'n1',
          title: 'KV Cache 原理',
          status: 'mastered',
          status_label: '已掌握',
          required: true,
          why: '',
          status_reason: '',
          assessment_criteria: '',
          action: { label: '', path: '' },
          suggested_prerequisites: [],
          confirmed_prerequisites: [],
          blocked: false,
          dependency_warning: false,
          review_due: false,
          concept_ids: [],
          dimensions: {},
          evidence: [],
          evidence_counts: { direct: 1, indirect_or_manual: 0, independent_high_confidence: 1 },
          task_count: 1,
        },
        {
          key: 'n2',
          title: '上下文工程',
          status: 'learning',
          status_label: '学习中',
          required: true,
          why: '',
          status_reason: '',
          assessment_criteria: '',
          action: { label: '', path: '' },
          suggested_prerequisites: [],
          confirmed_prerequisites: [],
          blocked: false,
          dependency_warning: false,
          review_due: false,
          concept_ids: [],
          dimensions: {},
          evidence: [],
          evidence_counts: { direct: 0, indirect_or_manual: 1, independent_high_confidence: 0 },
          task_count: 1,
        },
        {
          key: 'n3',
          title: '记忆沉淀策略',
          status: 'not_started',
          status_label: '未开始',
          required: true,
          why: '',
          status_reason: '',
          assessment_criteria: '',
          action: { label: '', path: '' },
          suggested_prerequisites: [],
          confirmed_prerequisites: [],
          blocked: false,
          dependency_warning: false,
          review_due: false,
          concept_ids: [],
          dimensions: {},
          evidence: [],
          evidence_counts: { direct: 0, indirect_or_manual: 0, independent_high_confidence: 0 },
          task_count: 0,
        },
      ],
    },
  ],
}

let host: HTMLDivElement
let root: Root
let client: QueryClient
let router: ReturnType<typeof createMemoryRouter>

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  localStorage.removeItem('mx_coach_roadmap_mini_open')
  api.getLearningRoadmap.mockReset().mockResolvedValue(sampleRoadmap)
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})

afterEach(async () => {
  await act(async () => root.unmount())
  router?.dispose()
  host.remove()
  client.clear()
  localStorage.removeItem('mx_coach_roadmap_mini_open')
})

it('renders collapsed progress pill, expands concise stages/nodes, collapses back, and links to /roadmap', async () => {
  router = createMemoryRouter(
    [
      { path: '/', element: <CoachRoadmapMiniCard userId={1} /> },
      { path: '/roadmap', element: <div>roadmap-destination</div> },
    ],
    { initialEntries: ['/'] },
  )

  await act(async () => {
    root.render(
      <QueryClientProvider client={client}>
        <RouterProvider router={router} />
      </QueryClientProvider>,
    )
  })
  await vi.waitFor(() => {
    expect(api.getLearningRoadmap).toHaveBeenCalled()
    expect(host.textContent).toContain('1/3')
  }, { timeout: 3000 })
  await act(async () => {})

  // Starts collapsed with compact metric & percentage
  const expandBtn = host.querySelector<HTMLButtonElement>('button[aria-label="展开学习进度"]')!
  expect(expandBtn).not.toBeNull()
  expect(expandBtn.getAttribute('aria-expanded')).toBe('false')
  expect(host.textContent).toContain('1/3')
  expect(host.textContent).toContain('33%')
  expect(host.textContent).not.toContain('KV Cache 原理')

  // Expand to show compact stage and node statuses
  await act(async () => { expandBtn.click() })
  expect(localStorage.getItem('mx_coach_roadmap_mini_open')).toBe('1')
  expect(host.textContent).toContain('Agent 工程实战')
  expect(host.textContent).toContain('阶段一 · 基础机制')
  expect(host.textContent).toContain('KV Cache 原理')
  expect(host.textContent).toContain('已掌握')
  expect(host.textContent).toContain('上下文工程')
  expect(host.textContent).toContain('学习中')
  expect(host.textContent).toContain('记忆沉淀策略')
  expect(host.textContent).toContain('未开始')

  // Collapse back
  const collapseBtn = host.querySelector<HTMLButtonElement>('button[aria-label="收起学习进度"]')!
  expect(collapseBtn.getAttribute('aria-expanded')).toBe('true')
  await act(async () => { collapseBtn.click() })
  expect(localStorage.getItem('mx_coach_roadmap_mini_open')).toBe('0')
  expect(host.querySelector('button[aria-label="展开学习进度"]')).not.toBeNull()

  // Re-expand and navigate to full roadmap
  await act(async () => {
    host.querySelector<HTMLButtonElement>('button[aria-label="展开学习进度"]')!.click()
  })
  const fullBtn = [...host.querySelectorAll<HTMLButtonElement>('button')].find(b => b.textContent?.includes('查看完整路线'))!
  await act(async () => { fullBtn.click() })
  expect(host.textContent).toContain('roadmap-destination')
})
