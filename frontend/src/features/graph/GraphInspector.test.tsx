import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { GraphInspector } from './GraphInspector'
import { ResolutionDrawer } from '../knowledgeLab/ResolutionDrawer'
import { TooltipProvider } from '../../ui'
import type { GraphNode } from '../../services/graphApi'

const learnerMocks = vi.hoisted(() => ({
  getConceptEvidence: vi.fn(),
  getConceptState: vi.fn(),
  getConceptDetail: vi.fn(),
  renameConcept: vi.fn(),
  addConceptAlias: vi.fn(),
  mergeConcept: vi.fn(),
  deleteConcept: vi.fn(),
  applyConceptOverride: vi.fn(),
  clearConceptOverride: vi.fn(),
  recomputeConceptState: vi.fn(),
  reviewConcept: vi.fn(),
  listLearnerConcepts: vi.fn(),
}))

const knowledgeMocks = vi.hoisted(() => ({
  listResolutionCandidates: vi.fn(),
  resolveKnowledgeCandidate: vi.fn(),
}))

vi.mock('../../services/learnerModelApi', async importOriginal => ({
  ...await importOriginal<typeof import('../../services/learnerModelApi')>(),
  ...learnerMocks,
}))

vi.mock('../../services/knowledgeApi', async importOriginal => ({
  ...await importOriginal<typeof import('../../services/knowledgeApi')>(),
  ...knowledgeMocks,
}))

function makeNode(id: number, name: string, overrides: Partial<GraphNode> = {}): GraphNode {
  return {
    id,
    name,
    description: null,
    mastery: 60,
    mastery_source: 'model',
    has_evidence: true,
    confidence: 0.7,
    forgetting_risk: 0.2,
    review_status: 'confirmed',
    source: 'material',
    link_counts: {},
    degree: 1,
    material_ids: [],
    hops: null,
    ...overrides,
  }
}

let host: HTMLDivElement
let root: Root
let client: QueryClient

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.resetAllMocks()
  learnerMocks.getConceptEvidence.mockResolvedValue({ items: [], total: 0, offset: 0, limit: 6 })
  learnerMocks.getConceptState.mockResolvedValue({
    user_id: 1,
    concept_id: 1,
    mastery_estimate: 60,
    confidence: 0.7,
    forgetting_risk: 0.2,
    attempt_count: 2,
    correct_count: 2,
    hint_count: 0,
    mastery_dimensions: {},
    manual_override: null,
    reliability: 0.8,
    model_version: 'v1',
    explanation_summary: {},
  })
  learnerMocks.getConceptDetail.mockResolvedValue({
    id: 1,
    name: '向量',
    source: 'material',
    review_status: 'confirmed',
    aliases: [{ id: 10, alias: 'Vector', source: 'user' }],
    source_evidence: [],
    neighborhood: { nodes: [], edges: [], links: [] },
    prerequisite_gaps: [],
  })
  learnerMocks.renameConcept.mockResolvedValue({})
  learnerMocks.addConceptAlias.mockResolvedValue({ id: 11, alias: '矢量' })
  learnerMocks.mergeConcept.mockResolvedValue({})
  learnerMocks.deleteConcept.mockResolvedValue({ deleted: true })
  learnerMocks.applyConceptOverride.mockResolvedValue({})
  learnerMocks.clearConceptOverride.mockResolvedValue({})
  learnerMocks.recomputeConceptState.mockResolvedValue({})
  learnerMocks.reviewConcept.mockResolvedValue({ id: 1, review_status: 'rejected' })
  learnerMocks.listLearnerConcepts.mockResolvedValue([])
  knowledgeMocks.listResolutionCandidates.mockResolvedValue([])

  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  client.clear()
  vi.unstubAllGlobals()
  document.querySelectorAll('[data-radix-portal]').forEach(n => n.remove())
})

async function clickByText(label: string) {
  const btn = [...document.body.querySelectorAll('button')].find(b => b.textContent?.trim() === label)
  expect(btn, `missing button ${label}`).toBeTruthy()
  await act(async () => {
    btn!.click()
    await Promise.resolve()
    await Promise.resolve()
  })
}

async function setFieldValue(id: string, value: string) {
  const el = document.getElementById(id) as HTMLInputElement | HTMLTextAreaElement
  expect(el, `missing field #${id}`).toBeTruthy()
  await act(async () => {
    const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype
    Object.getOwnPropertyDescriptor(proto, 'value')!.set!.call(el, value)
    el.dispatchEvent(new Event('input', { bubbles: true }))
    el.dispatchEvent(new Event('change', { bubbles: true }))
  })
}

describe('GraphInspector concept management & ResolutionDrawer routing', () => {
  it('supports renaming, adding alias, merging, overriding mastery, and deleting a concept in GraphInspector', async () => {
    const primary = makeNode(1, '向量')
    const duplicate = makeNode(2, '矢量')
    const onClose = vi.fn()

    await act(async () => root.render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <TooltipProvider>
            <GraphInspector
              node={primary}
              nodes={[primary, duplicate]}
              edges={[]}
              candidates={[primary, duplicate]}
              mode="global"
              highlightEdgeId={null}
              onSelect={vi.fn()}
              onClose={onClose}
              onToggleLocal={vi.fn()}
            />
          </TooltipProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    ))

    // Open the concept management collapsible section.
    const summary = [...host.querySelectorAll('summary')].find(el => el.textContent?.includes('概念管理'))!
    expect(summary).toBeTruthy()
    await act(async () => {
      summary.click()
      await Promise.resolve()
      await Promise.resolve()
    })
    await vi.waitFor(() => expect(host.textContent).toContain('别名：Vector'))

    // Rename
    await clickByText('改名')
    await setFieldValue('id-value', '欧几里得向量')
    await clickByText('保存')
    expect(learnerMocks.renameConcept).toHaveBeenCalledWith(1, '欧几里得向量')

    // Add alias
    await clickByText('添加别名')
    await setFieldValue('id-value', '自由向量')
    await clickByText('保存')
    expect(learnerMocks.addConceptAlias).toHaveBeenCalledWith(1, '自由向量')

    // Merge duplicate concept
    await clickByText('合并重复概念')
    await setFieldValue('id-value', '矢量')
    await clickByText('并入')
    expect(learnerMocks.mergeConcept).toHaveBeenCalledWith(1, 2)

    // Manual mastery override
    await clickByText('手动修正掌握度')
    await setFieldValue('ov-reason', '模拟考全部答对')
    await clickByText('应用修正')
    expect(learnerMocks.applyConceptOverride).toHaveBeenCalledWith(1, {
      mastery_estimate: 60,
      reason: '模拟考全部答对',
    })

    // Delete concept
    await clickByText('删除概念')
    const confirmBtns = [...document.body.querySelectorAll('button')].filter(b => b.textContent?.trim() === '删除概念')
    await act(async () => {
      confirmBtns[confirmBtns.length - 1]!.click()
      await Promise.resolve()
      await Promise.resolve()
    })
    expect(learnerMocks.deleteConcept).toHaveBeenCalledWith(1)
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('routes ResolutionDrawer duplicate concept merge entry directly to /graph?focus=pending', async () => {
    let currentRoute = ''
    function LocationSpy() {
      const loc = useLocation()
      currentRoute = `${loc.pathname}${loc.search}`
      return null
    }
    const onOpenChange = vi.fn()

    await act(async () => root.render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={['/knowledge-lab']}>
          <TooltipProvider>
            <LocationSpy />
            <Routes>
              <Route path="/knowledge-lab" element={<ResolutionDrawer open onOpenChange={onOpenChange} onResolved={vi.fn()} />} />
              <Route path="/graph" element={<div>graph-destination</div>} />
            </Routes>
          </TooltipProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    ))

    await vi.waitFor(() => expect(document.body.textContent).toContain('去知识星图合并重复概念'))
    await clickByText('去知识星图合并重复概念')
    expect(onOpenChange).toHaveBeenCalledWith(false)
    expect(currentRoute).toBe('/graph?focus=pending')
  })

  it('exposes quick reject and delete actions for confirmed nodes without expanding 概念管理 and renders distillation provenance badge', async () => {
    const distilled = makeNode(7, '特征值分解', { source: 'distillation', review_status: 'confirmed' })
    const onClose = vi.fn()

    await act(async () => root.render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <TooltipProvider>
            <GraphInspector
              node={distilled}
              nodes={[distilled]}
              edges={[]}
              candidates={[distilled]}
              mode="global"
              highlightEdgeId={null}
              onSelect={vi.fn()}
              onClose={onClose}
              onToggleLocal={vi.fn()}
            />
          </TooltipProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    ))

    // Provenance pill for distilled source
    expect(host.textContent).toContain('来自蒸馏')

    // 概念管理 remains collapsed while quick actions are immediately visible
    const manageDetails = [...host.querySelectorAll('details')].find(el => el.textContent?.includes('概念管理'))!
    expect(manageDetails.open).toBe(false)

    const rejectBtn = [...host.querySelectorAll('button')].find(b => b.textContent?.trim() === '不是知识点')
    const deleteBtn = [...host.querySelectorAll('button')].find(b => b.textContent?.trim() === '删除概念')
    expect(rejectBtn).toBeTruthy()
    expect(deleteBtn).toBeTruthy()
    expect(manageDetails.contains(rejectBtn!)).toBe(false)
    expect(manageDetails.contains(deleteBtn!)).toBe(false)

    // Clicking 不是知识点 marks as rejected and closes inspector
    await clickByText('不是知识点')
    expect(learnerMocks.reviewConcept).toHaveBeenCalledWith(7, 'rejected')
    expect(onClose).toHaveBeenCalledTimes(1)

    // Clicking 删除概念 opens the confirmation modal and deletes on confirm
    await clickByText('删除概念')
    await vi.waitFor(() => expect(document.body.textContent).toContain('删除概念「特征值分解」？'))
    const confirmBtns = [...document.body.querySelectorAll('button')].filter(b => b.textContent?.trim() === '删除概念')
    expect(confirmBtns.length).toBeGreaterThanOrEqual(2)
    await act(async () => {
      confirmBtns[confirmBtns.length - 1]!.click()
      await Promise.resolve()
      await Promise.resolve()
    })
    expect(learnerMocks.deleteConcept).toHaveBeenCalledWith(7)
    expect(onClose).toHaveBeenCalledTimes(2)
  })

  it('renders mindmap and manual source provenance badges in inspector header', async () => {
    const mindmapNode = makeNode(8, '链式法则', { source: 'mindmap' })
    await act(async () => root.render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <TooltipProvider>
            <GraphInspector
              node={mindmapNode}
              nodes={[mindmapNode]}
              edges={[]}
              candidates={[mindmapNode]}
              mode="global"
              highlightEdgeId={null}
              onSelect={vi.fn()}
              onClose={vi.fn()}
              onToggleLocal={vi.fn()}
            />
          </TooltipProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    ))
    expect(host.textContent).toContain('来自导图')

    const manualNode = makeNode(9, '自建节点', { source: 'manual' })
    await act(async () => root.render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <TooltipProvider>
            <GraphInspector
              node={manualNode}
              nodes={[manualNode]}
              edges={[]}
              candidates={[manualNode]}
              mode="global"
              highlightEdgeId={null}
              onSelect={vi.fn()}
              onClose={vi.fn()}
              onToggleLocal={vi.fn()}
            />
          </TooltipProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    ))
    expect(host.textContent).toContain('手动添加')
  })
})
