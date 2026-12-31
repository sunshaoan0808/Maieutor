import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setApiSessionUser } from './sessionScope'
import {
  computeProgressFromSources,
  getQuestionDistillationProgress,
  getQuestionTier2Analysis,
  listQuestionSources,
  normalizeQuestionProgress,
  planTargetedPractice,
  reportQuestionDispute,
  resolveQuestionDispute,
  runTier1QuestionScan,
  syncQuestionSources,
  type QuestionSourceItem,
} from './questionDistillationApi'

function mockJsonFetch(body: unknown, status = 200) {
  const fn = vi.fn().mockResolvedValue(
    new Response(JSON.stringify(body), {
      status,
      headers: { 'Content-Type': 'application/json' },
    }),
  )
  vi.stubGlobal('fetch', fn)
  return fn
}

beforeEach(() => setApiSessionUser(11))
afterEach(() => {
  vi.unstubAllGlobals()
  setApiSessionUser(null)
})

describe('questionDistillationApi', () => {
  it('fetches material and chapter progress via sources endpoint and normalizes fallback keys', async () => {
    const fetchMock = mockJsonFetch({
      material_id: 42,
      chapter_id: 7,
      progress: {
        total_sources: 12,
        tier1_scanned_count: 9,
        tier2_analyzed_count: 1,
        needs_check_count: 1,
        disputed_count: 0,
      },
      sources: [],
    })

    const progress = await getQuestionDistillationProgress(42, 7)
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/question-distillation/materials/42/sources?chapter_id=7',
      expect.objectContaining({ credentials: 'same-origin' }),
    )
    expect(progress).toEqual({
      total_indexed: 12,
      tier1_scanned: 9,
      tier2_deep: 1,
      needs_check: 1,
      disputed: 0,
      pending_scan: 1,
    })
  })

  it('lists question sources with optional query params', async () => {
    const fetchMock = mockJsonFetch({
      material_id: 5,
      chapter_id: null,
      progress: {
        total_indexed: 2,
        tier1_scanned: 2,
        tier2_deep: 0,
        needs_check: 0,
        disputed: 0,
        pending_scan: 0,
      },
      sources: [{ id: 101, stem: 'Q1', options: [], page_image_refs: [] }],
    })

    const res = await listQuestionSources(5, { includeInactive: true })
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/question-distillation/materials/5/sources?include_inactive=true',
      expect.any(Object),
    )
    expect(res.progress.total_indexed).toBe(2)
    expect(res.sources).toHaveLength(1)
  })

  it('syncs question sources (Tier 0) and runs Tier 1 scan via /sync', async () => {
    const syncMock = mockJsonFetch({
      material_id: 9,
      chapter_id: 3,
      synced_count: 8,
      tier1_result: null,
      progress: { total_indexed: 8, tier1_scanned: 0, tier2_deep: 0, needs_check: 0, disputed: 0, pending_scan: 8 },
    })

    const synced = await syncQuestionSources(9, 3)
    expect(synced.synced_count).toBe(8)
    expect(syncMock).toHaveBeenCalledWith(
      '/api/question-distillation/materials/9/sync',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({
          chapter_id: 3,
          source_kind: null,
          run_tier1: false,
          force_tier1: false,
        }),
      }),
    )

    const scanMock = mockJsonFetch({
      material_id: 9,
      chapter_id: null,
      synced_count: 8,
      tier1_result: { scanned: 8 },
      progress: { total_indexed: 8, tier1_scanned: 8, tier2_deep: 0, needs_check: 0, disputed: 0, pending_scan: 0 },
    })

    const scanned = await runTier1QuestionScan(9, undefined, { force: true })
    expect(scanned.progress.tier1_scanned).toBe(8)
    expect(scanMock).toHaveBeenCalledWith(
      '/api/question-distillation/materials/9/sync',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({
          chapter_id: null,
          source_kind: null,
          run_tier1: true,
          force_tier1: true,
        }),
      }),
    )
  })

  it('requests Tier 2 analysis, reports dispute, resolves dispute, and plans targeted practice', async () => {
    const analyzeMock = mockJsonFetch({ status: 'ready', question_source_id: 88 })
    const analysis = await getQuestionTier2Analysis(88, { force: true })
    expect(analysis.status).toBe('ready')
    expect(analyzeMock).toHaveBeenCalledWith(
      '/api/question-distillation/sources/88/analyze',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ chapter_distillation_text: '', force: true }),
      }),
    )

    const disputeMock = mockJsonFetch({
      status: 'ok',
      question_source_id: 88,
      dispute_state: 'disputed',
      dispute_note: '[wrong_answer] 应为 B',
    })
    const disputed = await reportQuestionDispute(88, {
      reason_code: 'wrong_answer',
      note: '应为 B',
    })
    expect(disputed.dispute_state).toBe('disputed')
    expect(disputeMock).toHaveBeenCalledWith(
      '/api/question-distillation/sources/88/dispute',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({
          reason_code: 'wrong_answer',
          note: '应为 B',
          corrected_answer: null,
          alternative_solution: null,
        }),
      }),
    )

    const resolveMock = mockJsonFetch({
      status: 'ok',
      action: 'apply_correction',
      question_source_id: 88,
      dispute_state: 'resolved_updated',
    })
    const resolved = await resolveQuestionDispute(88, {
      action: 'update_answer',
      corrected_answer: 'B',
      note: '教材勘误',
    })
    expect(resolved.dispute_state).toBe('resolved_updated')
    expect(resolveMock).toHaveBeenCalledWith(
      '/api/question-distillation/sources/88/dispute/resolve',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({
          action: 'apply_correction',
          corrected_answer: 'B',
          note: '教材勘误',
        }),
      }),
    )

    const planMock = mockJsonFetch({
      mode: 'practice',
      requested_count: 3,
      count: 1,
      items: [{
        item_id: 'var:v1',
        question_source_id: 88,
        source_kind: 'ai_variant',
        source_id: 9,
        chapter_id: 3,
        stem: '若将有界条件去掉，结论是否成立？',
        options: [],
        format: 'short_answer',
        usability_level: 'practice',
        grading_mode: 'guided_self_check',
        has_official_key: false,
        is_variant: true,
        grants_formal_mastery: false,
        needs_visual: false,
        page_image_refs: [],
        changed_conditions: ['去掉闭区间有界假设'],
      }],
    })
    const plan = await planTargetedPractice({
      material_id: 9,
      chapter_id: 3,
      count: 3,
      generate_counterfactual: true,
    })
    expect(plan.items[0].is_variant).toBe(true)
    expect(plan.items[0].grading_mode).toBe('guided_self_check')
    expect(planMock).toHaveBeenCalledWith(
      '/api/question-distillation/practice/plan',
      expect.objectContaining({ method: 'POST' }),
    )
  })

  it('computes mutually exclusive progress counts from source items', () => {
    const base = {
      source_kind: 'textbook_exercise',
      source_id: 1,
      chapter_id: 2,
      needs_visual: false,
      is_active: true,
      options: [],
      page_image_refs: [],
    }
    const sources: QuestionSourceItem[] = [
      { ...base, id: 1, usability_level: 'practice', dispute_state: 'none', tier1: null, tier2_ready: false },
      {
        ...base,
        id: 2,
        usability_level: 'practice',
        dispute_state: 'none',
        tier1: { status: 'ready', usability_level: 'practice', novel_vs_sibling: true },
        tier2_ready: false,
      },
      {
        ...base,
        id: 3,
        usability_level: 'verifiable',
        dispute_state: 'none',
        tier1: { status: 'ready', usability_level: 'verifiable', novel_vs_sibling: true },
        tier2_ready: true,
      },
      { ...base, id: 4, usability_level: 'needs_check', dispute_state: 'none', tier1: null, tier2_ready: false },
      { ...base, id: 5, usability_level: 'needs_check', dispute_state: 'disputed', tier1: null, tier2_ready: false },
    ]
    expect(computeProgressFromSources(sources)).toEqual({
      total_indexed: 5,
      tier1_scanned: 1,
      tier2_deep: 1,
      needs_check: 1,
      disputed: 1,
      pending_scan: 1,
    })
    expect(normalizeQuestionProgress(null).total_indexed).toBe(0)
  })
})
