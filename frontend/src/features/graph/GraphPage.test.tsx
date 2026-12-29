import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider, toast } from '../../ui'
import { ApiRequestError } from '../../services/apiClient'
import type { ConceptAITriageStatus, ConceptGraph, GraphQuery } from '../../services/graphApi'
import type { Insets } from './GraphCanvas'
import { GraphPage } from './GraphPage'
import s from './graph.module.css'

const mocks = vi.hoisted(() => ({
  canvas: vi.fn(),
  compact: true,
  getConceptGraph: vi.fn<(q?: GraphQuery) => Promise<ConceptGraph>>(),
  getConceptAiTriageStatus: vi.fn<(materialId?: number | null) => Promise<ConceptAITriageStatus>>(),
  startConceptAiTriage: vi.fn<(body?: { material_id?: number | null }) => Promise<ConceptAITriageStatus>>(),
  cancelConceptAiTriage: vi.fn<() => Promise<ConceptAITriageStatus>>(),
}))
vi.mock('../../services/graphApi', async importOriginal => {
  const actual = await importOriginal<typeof import('../../services/graphApi')>()
  return {
    ...actual,
    getConceptGraph: (q?: GraphQuery) => mocks.getConceptGraph(q),
    getConceptAiTriageStatus: (materialId?: number | null) => mocks.getConceptAiTriageStatus(materialId),
    startConceptAiTriage: (body?: { material_id?: number | null }) => mocks.startConceptAiTriage(body),
    cancelConceptAiTriage: () => mocks.cancelConceptAiTriage(),
  }
})
vi.mock('./GraphCanvas', async () => {
  const { forwardRef } = await import('react')
  return { GraphCanvas: forwardRef(function Canvas(props, _ref) {
    mocks.canvas(props)
    return <div data-testid="canvas" />
  }) }
})
vi.mock('./GraphInspector', () => ({
  GRAPH_QUERY_ROOT: ['concepts', 'graph'],
  GraphInspector: () => <aside data-testid="inspector" />,
}))
vi.mock('../../app/shell/shellStore', () => ({ usePageChrome: () => {} }))
vi.mock('../../app/useMediaQuery', () => ({
  useIsCompact: () => mocks.compact,
  usePrefersReducedMotion: () => true,
}))

// These are structural/source contracts, not a substitute for 360px browser layout QA.
const fsModule = 'node:fs'
const { readFileSync } = await import(/* @vite-ignore */ fsModule) as {
  readFileSync(path: string, encoding: 'utf8'): string
}
const css = readFileSync('src/features/graph/graph.module.css', 'utf8')
const data: ConceptGraph = {
  nodes: Array.from({ length: 8 }, (_, i) => ({
    id: i + 1, name: 'AnExtremelyLongUnbrokenEnglishConceptNameThatMustNotCoverGraphControls',
    mastery: 40, mastery_source: 'model', has_evidence: true, confidence: 0.7,
    forgetting_risk: 0.2, review_status: 'confirmed', source: 'material',
    link_counts: {}, degree: 0, material_ids: [], hops: null,
  })),
  edges: [], materials: [], focus_id: null, depth: null, material_id: null,
  total_concepts: 8, truncated: false,
}

function idleTriageStatus(): ConceptAITriageStatus {
  return {
    status: 'idle',
    job_id: null,
    phase: 'idle',
    total_pending_initial: 0,
    total_ai_targets: 0,
    processed_ai: 0,
    percent: 0,
    completed_batches: 0,
    total_batches: 0,
    rule_rejected: 0,
    ai_confirmed: 0,
    ai_rejected: 0,
    uncertain: 0,
    remaining_pending: 0,
    estimated_seconds_remaining: null,
  }
}

let host: HTMLDivElement
let root: Root
let client: QueryClient
let resizeMap: (() => void) | undefined
let latestSearch = ''

function LocationSpy() {
  const loc = useLocation()
  latestSearch = loc.search
  return null
}

function canvasProps() {
  return mocks.canvas.mock.lastCall![0] as { insets: Insets; onSelect: (id: number) => void }
}

async function flushUi(rounds = 4) {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await Promise.resolve()
      await new Promise(resolve => setTimeout(resolve, 0))
    })
  }
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  mocks.compact = true
  mocks.canvas.mockClear()
  mocks.getConceptGraph.mockReset()
  mocks.getConceptGraph.mockResolvedValue(data)
  mocks.getConceptAiTriageStatus.mockReset()
  mocks.getConceptAiTriageStatus.mockResolvedValue(idleTriageStatus())
  mocks.startConceptAiTriage.mockReset()
  mocks.cancelConceptAiTriage.mockReset()
  latestSearch = ''
  localStorage.clear()
  vi.stubGlobal('ResizeObserver', class {
    constructor(private callback: ResizeObserverCallback) {}
    observe(element: HTMLElement) {
      if (element.classList.contains(s.mapArea)) {
        resizeMap = () => this.callback([{ contentRect: { height: 400 } } as ResizeObserverEntry], this as unknown as ResizeObserver)
        resizeMap()
      }
    }
    disconnect() {}
  })
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['concepts', 'graph', 'global'], data)
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  client.clear()
  host.remove()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})
function render(initialEntry = '/graph') {
  act(() => root.render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <MemoryRouter initialEntries={[initialEntry]}>
          <LocationSpy />
          <GraphPage />
        </MemoryRouter>
      </TooltipProvider>
    </QueryClientProvider>,
  ))
}

describe('graph flow layout', () => {
  it('keeps search/chips, toolbar and sparse hint in one flow region outside canvas tools', () => {
    render()
    const top = host.querySelector(`.${s.topArea}`)!
    const map = host.querySelector(`.${s.mapArea}`)!
    expect(top.contains(host.querySelector('[aria-label="搜索知识点"]'))).toBe(true)
    expect(top.contains(host.querySelector('[aria-label="星图聚光筛选"]'))).toBe(true)
    expect(top.contains(host.querySelector('[aria-label="视图"]'))).toBe(true)
    expect(top.contains(host.querySelector('[role="status"]'))).toBe(true)
    expect(map.contains(host.querySelector('[aria-label="视图控制"]'))).toBe(true)
    expect(map.contains(top)).toBe(false)
    const weak = host.querySelector<HTMLButtonElement>('button[data-tone="weak"]')!
    expect(weak.textContent).toContain('8')
    expect(weak.disabled).toBe(false)
    expect(css).toMatch(/\.topArea\s*\{[^}]*display: flex;[^}]*flex-wrap: wrap;/)
    expect(css).toMatch(/\.topLeft\s*\{[^}]*position: relative;/)
    expect(css).toMatch(/\.topRight\s*\{[^}]*position: relative;[^}]*flex-wrap: wrap;/)
    expect(css).toMatch(/\.hint\s*\{(?![^}]*position: absolute)[^}]*display: flex;/)
    expect(css).toContain('overflow-wrap: anywhere')
    expect(css).toContain("[role='radio']")
    expect(css).toMatch(/\.topRight > \*\s*\{[^}]*min-width: 0;[^}]*max-width: 100%;/)
  })

  it('uses map-local height for compact inspector insets, not window height', () => {
    render()
    act(() => canvasProps().onSelect(1))
    act(() => resizeMap?.())
    expect(canvasProps().insets.bottom).toBe(216)
    expect(host.querySelector(`.${s.mapArea}`)!.contains(host.querySelector('[data-testid="inspector"]'))).toBe(true)
    expect(host.querySelector('[role="status"]')).toBeNull()
  })

  it('prevents horizontal overflow in BatchCleanupPopover list rows', () => {
    expect(css).toMatch(/\.batchList\s*\{[^}]*overflow-x: hidden;/)
    expect(css).toMatch(/\.batchRow > label\s*\{[^}]*min-width: 0;/)
    expect(css).toMatch(/\.batchName\s*\{[^}]*min-width: 0;[^}]*text-overflow: ellipsis;/)
  })
})

describe('missing concept local fallback & background AI triage', () => {
  it('clears concept & mode without looping when truncated global graph falls back to missing local concept (404)', async () => {
    const infoSpy = vi.spyOn(toast, 'info').mockImplementation(() => '')
    const errorSpy = vi.spyOn(toast, 'error').mockImplementation(() => '')
    const truncatedGraph: ConceptGraph = { ...data, truncated: true, total_concepts: 900 }
    client.setQueryData(['concepts', 'graph', 'global'], truncatedGraph)
    mocks.getConceptGraph.mockImplementation(async (q?: GraphQuery) => {
      if (q?.focusId === 999) {
        throw new ApiRequestError('概念不存在', { status: 404 })
      }
      return truncatedGraph
    })

    render('/graph?concept=999')
    await flushUi(6)

    const localCalls = mocks.getConceptGraph.mock.calls.filter(([q]) => q?.focusId === 999)
    expect(localCalls).toHaveLength(1)
    const settled = new URLSearchParams(latestSearch)
    expect(settled.get('mode')).toBeNull()
    expect(settled.get('concept')).toBeNull()
    expect(host.querySelector('[aria-label="局部图谱的层数"]')).toBeNull()
    expect(host.querySelector('[aria-label="视图"] [role="radio"][aria-checked="true"]')?.textContent).toContain('全局')
    expect(errorSpy).not.toHaveBeenCalled()
    expect(infoSpy).toHaveBeenCalledTimes(1)
    expect(infoSpy).toHaveBeenCalledWith('该知识点已被清理或不在当前图谱中')
  })

  it('starts background AI triage with live progress bar, ETA, reassurance hint, and stop action', async () => {
    const pendingGraph: ConceptGraph = {
      ...data,
      nodes: data.nodes.map((node, index) => (
        index < 3 ? { ...node, review_status: 'pending' as const } : node
      )),
    }
    client.setQueryData(['concepts', 'graph', 'global'], pendingGraph)
    mocks.getConceptGraph.mockResolvedValue(pendingGraph)

    const runningStatus: ConceptAITriageStatus = {
      status: 'running',
      job_id: 'triage-job-1',
      phase: 'ai_review',
      total_pending_initial: 105,
      total_ai_targets: 100,
      processed_ai: 35,
      percent: 35,
      completed_batches: 1,
      total_batches: 3,
      rule_rejected: 5,
      ai_confirmed: 20,
      ai_rejected: 15,
      uncertain: 0,
      remaining_pending: 65,
      estimated_seconds_remaining: 20,
    }
    const cancelledStatus: ConceptAITriageStatus = {
      ...runningStatus,
      status: 'cancelled',
      phase: 'cancelled',
      estimated_seconds_remaining: null,
      finished_at: '2026-12-29T06:20:00Z',
    }
    mocks.startConceptAiTriage.mockResolvedValue(runningStatus)
    mocks.cancelConceptAiTriage.mockResolvedValue(cancelledStatus)

    render('/graph')
    await flushUi()

    const cleanupTrigger = Array.from(host.querySelectorAll('button')).find(btn => btn.textContent?.includes('批量整理'))
    expect(cleanupTrigger).toBeTruthy()
    act(() => cleanupTrigger!.click())
    await flushUi()

    const startBtn = Array.from(document.body.querySelectorAll('button')).find(btn => btn.textContent?.includes('AI 智能筛查'))
    expect(startBtn).toBeTruthy()
    act(() => startBtn!.click())
    await flushUi()

    expect(mocks.startConceptAiTriage).toHaveBeenCalledWith({ material_id: null })
    const progressbar = document.body.querySelector('[role="progressbar"]')
    expect(progressbar).toBeTruthy()
    expect(progressbar?.getAttribute('aria-valuenow')).toBe('35')
    expect(document.body.textContent).toContain('35%')
    expect(document.body.textContent).toContain('已处理 35 / 100（第 1/3 批）')
    expect(document.body.textContent).toContain('约剩 20 秒')
    expect(document.body.textContent).toContain('离开此页或关闭窗口也会在后台继续运行')
    expect(host.querySelector('button[data-tone="triage"]')?.textContent).toContain('AI 筛查中 35%')

    const stopBtn = Array.from(document.body.querySelectorAll('button')).find(btn => btn.textContent?.trim() === '停止')
    expect(stopBtn).toBeTruthy()
    act(() => stopBtn!.click())
    await flushUi()

    expect(mocks.cancelConceptAiTriage).toHaveBeenCalledTimes(1)
    expect(document.body.querySelector('[role="progressbar"]')).toBeNull()
  })

  it('automatically restores live progress UI when re-entering graph while triage is already running', async () => {
    const runningStatus: ConceptAITriageStatus = {
      status: 'running',
      job_id: 'triage-job-existing',
      phase: 'ai_review',
      total_pending_initial: 50,
      total_ai_targets: 50,
      processed_ai: 30,
      percent: 60,
      completed_batches: 2,
      total_batches: 3,
      rule_rejected: 0,
      ai_confirmed: 18,
      ai_rejected: 12,
      uncertain: 0,
      remaining_pending: 20,
      estimated_seconds_remaining: 15,
    }
    mocks.getConceptAiTriageStatus.mockResolvedValue(runningStatus)

    render('/graph')
    await flushUi()

    const triagePill = host.querySelector<HTMLButtonElement>('button[data-tone="triage"]')
    expect(triagePill).toBeTruthy()
    expect(triagePill?.textContent).toContain('AI 筛查中 60%')

    act(() => triagePill!.click())
    await flushUi()

    const progressbar = document.body.querySelector('[role="progressbar"]')
    expect(progressbar).toBeTruthy()
    expect(progressbar?.getAttribute('aria-valuenow')).toBe('60')
    expect(document.body.textContent).toContain('60%')
    expect(document.body.textContent).toContain('已处理 30 / 50（第 2/3 批）')
    expect(document.body.textContent).toContain('约剩 15 秒')
    expect(document.body.textContent).toContain('离开此页或关闭窗口也会在后台继续运行')
  })
})
