import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { QuestionDistillationPill } from './QuestionDistillationPill'
import type { QuestionSourcesResponse } from '../../services/questionDistillationApi'

const apiMocks = vi.hoisted(() => ({
  listQuestionSources: vi.fn(),
  runTier1QuestionScan: vi.fn(),
  syncQuestionSources: vi.fn(),
}))

vi.mock('../../services/questionDistillationApi', async original => {
  const actual = await original<typeof import('../../services/questionDistillationApi')>()
  return {
    ...actual,
    listQuestionSources: (...args: unknown[]) => apiMocks.listQuestionSources(...args),
    runTier1QuestionScan: (...args: unknown[]) => apiMocks.runTier1QuestionScan(...args),
    syncQuestionSources: (...args: unknown[]) => apiMocks.syncQuestionSources(...args),
  }
})

let host: HTMLDivElement
let root: Root
let qc: QueryClient

function makeResponse(overrides: Partial<QuestionSourcesResponse> = {}): QuestionSourcesResponse {
  return {
    material_id: 12,
    chapter_id: null,
    progress: {
      total_indexed: 22,
      tier1_scanned: 22,
      tier2_deep: 0,
      needs_check: 0,
      disputed: 0,
      pending_scan: 0,
    },
    sources: [
      {
        id: 501,
        source_kind: 'textbook_exercise',
        source_id: 12,
        chapter_id: 101,
        item_no: '1.1',
        stem: '证明闭区间上的连续函数一定有界。',
        options: [],
        page_image_refs: [],
        needs_visual: false,
        is_active: true,
        usability_level: 'verifiable',
        dispute_state: 'none',
        tier1: { status: 'ready', usability_level: 'verifiable', novel_vs_sibling: true },
        tier2_ready: false,
      },
    ],
    ...overrides,
  }
}

async function renderPill(node: JSX.Element) {
  await act(async () => {
    root.render(<QueryClientProvider client={qc}>{node}</QueryClientProvider>)
  })
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  apiMocks.listQuestionSources.mockReset()
  apiMocks.runTier1QuestionScan.mockReset()
  apiMocks.syncQuestionSources.mockReset()
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
})

describe('QuestionDistillationPill', () => {
  it('stays hidden when there are no indexed question sources', async () => {
    const empty = makeResponse({
      progress: {
        total_indexed: 0,
        tier1_scanned: 0,
        tier2_deep: 0,
        needs_check: 0,
        disputed: 0,
        pending_scan: 0,
      },
      sources: [],
    })
    await renderPill(<QuestionDistillationPill materialId={12} prefetched={empty} />)
    expect(host.querySelector('[data-question-distillation-pill]')).toBeNull()
  })

  it('renders quiet scanned pill without warning dot or scan button when healthy', async () => {
    await renderPill(<QuestionDistillationPill materialId={12} prefetched={makeResponse()} />)
    expect(host.textContent).toContain('题源 22 · 已轻扫 22')
    expect(host.textContent).not.toContain('一键轻扫')
    expect(host.querySelector('[data-warning-dot]')).toBeNull()
  })

  it('renders pending scan action, transitions through scanning state, and shows warning dot when disputed', async () => {
    let resolveScan!: (value: unknown) => void
    apiMocks.runTier1QuestionScan.mockImplementation(
      () => new Promise(resolve => { resolveScan = resolve }),
    )

    const pending = makeResponse({
      progress: {
        total_indexed: 10,
        tier1_scanned: 4,
        tier2_deep: 0,
        needs_check: 0,
        disputed: 1,
        pending_scan: 5,
      },
    })

    await renderPill(<QuestionDistillationPill materialId={12} chapterId={null} prefetched={pending} />)
    expect(host.textContent).toContain('待轻扫 5 题')
    expect(host.querySelector('[data-warning-dot="true"]')).not.toBeNull()

    const scanBtn = [...host.querySelectorAll('button')].find(btn => btn.textContent?.trim() === '一键轻扫')
    expect(scanBtn).toBeTruthy()

    await act(async () => {
      scanBtn!.click()
    })
    expect(apiMocks.runTier1QuestionScan).toHaveBeenCalledWith(12, undefined)
    expect(host.textContent).toContain('轻扫中…')

    await act(async () => {
      resolveScan({
        material_id: 12,
        chapter_id: null,
        synced_count: 10,
        tier1_result: { scanned: 5 },
        progress: {
          total_indexed: 10,
          tier1_scanned: 9,
          tier2_deep: 0,
          needs_check: 0,
          disputed: 1,
          pending_scan: 0,
        },
      })
    })
    expect(host.textContent).toContain('题源 10 · 已轻扫 9')
  })

  it('scopes chapter counts from prefetched material sources without extra network requests', async () => {
    const prefetched = makeResponse({
      sources: [
        {
          id: 601,
          source_kind: 'textbook_exercise',
          source_id: 12,
          chapter_id: 101,
          item_no: '1',
          stem: '第 101 章题源',
          options: [],
          page_image_refs: [],
          needs_visual: false,
          is_active: true,
          usability_level: 'practice',
          dispute_state: 'none',
          tier1: null,
          tier2_ready: false,
        },
        {
          id: 602,
          source_kind: 'textbook_exercise',
          source_id: 12,
          chapter_id: 202,
          item_no: '2',
          stem: '第 202 章题源',
          options: [],
          page_image_refs: [],
          needs_visual: false,
          is_active: true,
          usability_level: 'verifiable',
          dispute_state: 'none',
          tier1: { status: 'ready', usability_level: 'verifiable', novel_vs_sibling: true },
          tier2_ready: false,
        },
      ],
    })

    await renderPill(<QuestionDistillationPill materialId={12} chapterId={101} prefetched={prefetched} compact />)
    expect(apiMocks.listQuestionSources).not.toHaveBeenCalled()
    expect(host.textContent).toContain('待轻扫 1 题')
  })
})
