import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { MasteryMapData } from '../../services/learningApi'
import { MaterialMasteryPanel } from './MaterialMasteryPanel'

;(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const getMasteryMap = vi.fn<() => Promise<MasteryMapData>>()
const listLearnerConcepts = vi.fn()
const getLearningRecommendations = vi.fn()

vi.mock('../../services/learningApi', () => ({
  getMasteryMap: () => getMasteryMap(),
}))

vi.mock('../../services/learnerModelApi', () => ({
  listLearnerConcepts: () => listLearnerConcepts(),
  getLearningRecommendations: () => getLearningRecommendations(),
}))

const roots: Root[] = []

afterEach(() => {
  while (roots.length) roots.pop()?.unmount()
  document.body.innerHTML = ''
  vi.clearAllMocks()
})

async function renderPanel(mapData: MasteryMapData) {
  getMasteryMap.mockResolvedValue(mapData)
  listLearnerConcepts.mockResolvedValue([])
  getLearningRecommendations.mockResolvedValue([])
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const host = document.createElement('div')
  document.body.appendChild(host)
  const root = createRoot(host)
  roots.push(root)
  await act(async () => {
    root.render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <MaterialMasteryPanel />
        </MemoryRouter>
      </QueryClientProvider>,
    )
  })
  await act(async () => {
    await new Promise(r => setTimeout(r, 0))
  })
  return host
}

describe('MaterialMasteryPanel', () => {
  it('shows weak missed-answer state instead of 已验证 100% / 很扎实 when estimate is null and recent_missed_concepts > 0', async () => {
    const host = await renderPanel({
      materials: [
        {
          material_id: 1,
          material_title: 'RAG 检索样题',
          average_mastery: null,
          chapter_count: 1,
          chapters: [
            {
              chapter_id: 11,
              chapter_title: '召回与重排边界',
              mastery_level: null,
              band: 'unknown',
              mastery_projection: {
                chapter_id: 11,
                estimate: null,
                confidence: 0.6,
                coverage: 1,
                observed_concepts: 1,
                total_concepts: 1,
                recent_missed_concepts: 1,
                source_counts: { quiz: 1, review: 0, application: 0, explanation: 0 },
                model_version: 'v1',
                evidence_insufficient: true,
                reason: 'evidence_insufficient',
                as_of: '2026-12-15T00:00:00Z',
              },
            },
          ],
        },
      ],
      weak_points: [],
    })

    expect(host.textContent).toContain('答错 1')
    expect(host.textContent).toContain('已测 1 · 最近答错 1')
    expect(host.textContent).not.toContain('已验证 100%')

    const tile = host.querySelector<HTMLButtonElement>('button[data-tone]')
    expect(tile?.getAttribute('data-tone')).toBe('weak')
    expect(tile?.getAttribute('data-level')).toBe('1')
    const aria = tile?.getAttribute('aria-label') ?? ''
    expect(aria).toContain('最近答错 1 项')
    expect(aria).not.toContain('很扎实')
  })

  it('shows neutral gathering-evidence state when observed without misses and estimate is still null', async () => {
    const host = await renderPanel({
      materials: [
        {
          material_id: 2,
          material_title: '算法导论',
          average_mastery: null,
          chapter_count: 1,
          chapters: [
            {
              chapter_id: 22,
              chapter_title: '最短路径',
              mastery_level: null,
              band: 'unknown',
              mastery_projection: {
                chapter_id: 22,
                estimate: null,
                confidence: 0.6,
                coverage: 1,
                observed_concepts: 1,
                total_concepts: 1,
                recent_missed_concepts: 0,
                source_counts: { quiz: 1, review: 0, application: 0, explanation: 0 },
                model_version: 'v1',
                evidence_insufficient: true,
                reason: 'evidence_insufficient',
                as_of: '2026-12-15T00:00:00Z',
              },
            },
          ],
        },
      ],
      weak_points: [],
    })

    expect(host.textContent).toContain('证据积累中')
    expect(host.textContent).not.toContain('已验证 100%')

    const tile = host.querySelector<HTMLButtonElement>('button[data-tone]')
    expect(tile?.getAttribute('data-tone')).toBe('unverified')
    expect(tile?.getAttribute('data-level')).toBe('0')
    expect(tile?.getAttribute('aria-label')).not.toContain('很扎实')
  })
})
