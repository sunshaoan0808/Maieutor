import { act, Suspense } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, afterEach, expect, it, vi } from 'vitest'
import { ConceptDetail } from './ConceptDetail'
import { MasteryRedirect } from '../../App'
import { TooltipProvider } from '../../ui'
import type { ConceptSummary } from '../../services/learnerModelApi'

vi.mock('../../services/materialApi', () => ({ listMaterials: async () => [] }))
vi.mock('../../services/learningApi', async importOriginal => ({
  ...await importOriginal<typeof import('../../services/learningApi')>(),
  getMasteryMap: async () => ({ materials: [] }),
}))
vi.mock('../../services/learnerModelApi', async importOriginal => ({
  ...await importOriginal<typeof import('../../services/learnerModelApi')>(),
  listLearnerConcepts: async () => [{ id: 7, name: '向量', mastery: 35, mastery_source: 'model', mastery_model_version: 'v1', source: 'material', link_count: 1, review_status: 'confirmed' }],
  getLearningRecommendations: async () => ({ items: [], total: 0, generated_at: '', model_version: 'v1' }),
  getConceptState: async () => ({ mastery_estimate: 45, confidence: 0.6, forgetting_risk: 0.2, attempt_count: 2, correct_count: 1, mastery_dimensions: {}, explanation_summary: { direct_evidence_count: 2 }, model_version: 'concept-v1' }),
  getConceptDetail: async () => ({ prerequisite_gaps: [], source_evidence: [], aliases: [] }),
  getConceptEvidence: async () => ({ items: [], total: 0 }),
  addConceptEvidence: async () => ({ mastery_scope: 'concept', mastery_before: 35, mastery_after: 45, mastery_model_version: 'concept-v1', mastery_reason: null, mastery_confidence: 0.6,
    state: { mastery_estimate: 45 }, coach_attribution: { ok: false } }),
}))
let root: Root, host: HTMLDivElement, client: QueryClient
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  host = document.createElement('div'); document.body.append(host); root = createRoot(host)
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
})
afterEach(() => { act(() => root.unmount()); host.remove(); client.clear(); vi.unstubAllGlobals() })
it('keeps the practice result after clearing coach URL parameters and offers a learner next step', async () => {
  const concept = { id: 7, name: '向量', mastery: 35 } as ConceptSummary
  await act(async () => root.render(<QueryClientProvider client={client}><MemoryRouter initialEntries={['/mastery?coach_attempt=a1&practice=retrieval_practice&coach_concept=7']}><TooltipProvider><ConceptDetail concept={concept} concepts={[concept]} onSelect={() => {}} onChanged={() => {}} onDeleted={() => {}} /></TooltipProvider></MemoryRouter></QueryClientProvider>))
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
  const input = host.querySelector('textarea')!
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(input, '向量具有大小和方向，可以用来表示位移。')
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await act(async () => Array.from(host.querySelectorAll('button')).find(b => b.textContent?.includes('想起一部分'))!.click())
  const result = host.querySelector('[aria-label="练习结果"]')!
  expect(result).not.toBeNull()
  expect(result.textContent).toContain('35% → 45%')
  expect(result.textContent).toContain('概念掌握估计')
  expect(result.textContent).toContain('本次自评练习')
  expect(result.textContent).toContain('去复习')
  expect(result.textContent).not.toMatch(/证据|归因|投影|outbox/)
})

it('marks practice_done=1 on submit so MasteryRedirect keeps the practice feedback card mounted', async () => {
  let latestLocation = ''
  function LocationSpy() {
    const loc = useLocation()
    latestLocation = `${loc.pathname}${loc.search}`
    return null
  }
  await act(async () => root.render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/mastery?view=concepts&concept=7&coach_attempt=a1&practice=retrieval_practice&coach_concept=7']}>
        <TooltipProvider>
          <LocationSpy />
          <Suspense fallback={<div>loading</div>}>
            <Routes>
              <Route path="/mastery" element={<MasteryRedirect />} />
              <Route path="/graph" element={<div>redirected-to-graph</div>} />
              <Route path="/roadmap" element={<div>redirected-to-roadmap</div>} />
            </Routes>
          </Suspense>
        </TooltipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  ))
  await vi.waitFor(() => expect(host.querySelector('textarea')).not.toBeNull())
  const input = host.querySelector('textarea')!
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(input, '向量具有大小和方向，可以用来表示位移。')
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await act(async () => Array.from(host.querySelectorAll('button')).find(b => b.textContent?.includes('想起一部分'))!.click())
  await vi.waitFor(() => expect(host.querySelector('[aria-label="练习结果"]')).not.toBeNull())
  expect(latestLocation).toContain('practice_done=1')
  expect(latestLocation).not.toContain('coach_attempt=')
  expect(latestLocation).not.toContain('practice=')
  expect(host.textContent).not.toContain('redirected-to-graph')
  expect(host.querySelector('[aria-label="练习结果"]')?.textContent).toContain('35% → 45%')
})
