import { apiFetch, type ApiFetchOptions } from './apiClient'

export type QuestionUsabilityLevel = 'verifiable' | 'practice' | 'needs_check' | 'reserved' | string
export type QuestionDisputeState = 'none' | 'disputed' | 'resolved_valid' | 'resolved_updated' | string
export type QuestionGradingMode = 'verifiable_key' | 'guided_self_check' | 'formal_reserved' | 'needs_check' | string
export type QuestionVariantGoal =
  | 'minimal_counterfactual'
  | 'boundary_contrast'
  | 'transfer_practice'
  | 'error_clarification'
  | string

export interface QuestionDistillationProgress {
  total_indexed: number
  tier1_scanned: number
  tier2_deep: number
  needs_check: number
  disputed: number
  pending_scan: number
  reserved?: number
}

export interface RawQuestionDistillationProgress {
  total_indexed?: number
  tier1_scanned?: number
  tier2_deep?: number
  needs_check?: number
  disputed?: number
  pending_scan?: number
  reserved?: number
  // Fallback keys from _compute_local_progress
  total_sources?: number
  indexed_count?: number
  tier1_scanned_count?: number
  tier2_analyzed_count?: number
  needs_check_count?: number
  disputed_count?: number
  reserved_count?: number
}

export interface QuestionTier1Info {
  status: string
  usability_level: QuestionUsabilityLevel
  capability_tag?: string | null
  structural_signature?: string | null
  novel_vs_sibling: boolean
  payload?: Record<string, unknown>
}

export interface QuestionSourceItem {
  id: number
  source_kind: string
  source_id: number
  chapter_id: number | null
  source_revision?: string | null
  locator?: string | null
  part_path?: string | null
  item_no?: string | null
  item_revision?: string | null
  parent_ref?: string | null
  page_no?: number | null
  line_no?: number | null
  needs_visual: boolean
  is_active: boolean
  usability_level: QuestionUsabilityLevel
  dispute_state: QuestionDisputeState
  dispute_note?: string | null
  tier1: QuestionTier1Info | null
  tier2_ready: boolean
  shared_context?: string | null
  stem?: string | null
  options: string[]
  official_answer?: string | null
  answer_origin?: string | null
  answer_source_ref?: string | null
  page_image_refs: string[]
  reserved_redacted?: boolean
  created_at?: string | null
  updated_at?: string | null
}

export interface QuestionSourcesResponse {
  material_id: number
  chapter_id: number | null
  progress: QuestionDistillationProgress
  sources: QuestionSourceItem[]
}

export interface ListQuestionSourcesParams {
  chapterId?: number | null
  chapter_id?: number | null
  includeInactive?: boolean
  include_inactive?: boolean
  quiet?: boolean
}

export interface SyncQuestionSourcesOptions {
  source_kind?: string | null
  run_tier1?: boolean
  force_tier1?: boolean
  quiet?: boolean
}

export interface SyncQuestionSourcesResponse {
  material_id: number
  chapter_id: number | null
  synced_count: number
  tier1_result: Record<string, unknown> | null
  progress: QuestionDistillationProgress
}

export interface QuestionTier2AnalysisResponse {
  status?: string
  question_source_id?: number
  item_revision?: string
  usability_level?: QuestionUsabilityLevel
  payload?: Record<string, unknown>
  reserved_redacted?: boolean
  [key: string]: unknown
}

export interface ReportQuestionDisputePayload {
  reason_code: string
  note?: string
  corrected_answer?: string | null
  alternative_solution?: string | null
}

export type ResolveDisputeAction = 'confirm_valid' | 'apply_correction'

export interface ResolveQuestionDisputePayload {
  action: ResolveDisputeAction | 'update_answer'
  corrected_answer?: string | null
  note?: string
}

export interface QuestionDisputeResponse {
  status: string
  action?: string
  question_source_id: number
  dispute_state: QuestionDisputeState
  dispute_note?: string | null
  item_revision?: string
  answer_origin?: string | null
  official_answer?: string | null
  usability_level?: QuestionUsabilityLevel
  updated_analyses?: number
  retracted_wrong_question_id?: number | null
}

export interface PlanTargetedPracticePayload {
  material_id?: number | null
  chapter_id?: number | null
  target_goal?: string
  count?: number
  mode?: 'practice' | 'formal'
  explain_first?: boolean
  originals_only?: boolean
  generate_counterfactual?: boolean
  learner_wrong_answer?: string
}

export interface TargetedPracticeItem {
  item_id: string
  variant_id?: string
  question_source_id: number
  parent_source_id?: number | null
  parent_item_revision?: string
  item_revision?: string
  source_kind: string
  source_id: number
  chapter_id: number | null
  locator?: string
  part_path?: string
  item_no?: string
  shared_context?: string
  stem: string
  options: string[]
  format: 'short_answer' | 'choice' | string
  usability_level: QuestionUsabilityLevel
  grading_mode: QuestionGradingMode
  has_official_key: boolean
  is_variant: boolean
  grants_formal_mastery: boolean
  needs_visual: boolean
  page_image_refs: string[]
  capability_tag?: string
  structural_signature?: string
  novel_vs_sibling?: boolean
  selection_reason?: string
  tier2_ready?: boolean
  goal?: QuestionVariantGoal
  kept_conditions?: string[]
  changed_conditions?: string[]
  expected_shift?: string
  rubric?: string
  verified?: boolean
  verification_note?: string
  dispute_state?: QuestionDisputeState
  dispute_note?: string | null
}

export interface TargetedPracticePlanResponse {
  plan_id?: string
  plan_revision?: string
  mode: 'practice' | 'formal' | string
  material_id?: number | null
  chapter_id?: number | null
  target_goal?: string
  requested_count: number
  count: number
  items: TargetedPracticeItem[]
  shortage_reason?: string | null
  practice_fallback_available?: boolean
  cold_start_used?: boolean
  generated_variant_count?: number
  explain_first?: boolean
}

export function normalizeQuestionProgress(
  raw?: RawQuestionDistillationProgress | null,
): QuestionDistillationProgress {
  if (!raw || typeof raw !== 'object') {
    return {
      total_indexed: 0,
      tier1_scanned: 0,
      tier2_deep: 0,
      needs_check: 0,
      disputed: 0,
      pending_scan: 0,
    }
  }
  const total = Number(raw.total_indexed ?? raw.indexed_count ?? raw.total_sources ?? 0)
  const tier1 = Number(raw.tier1_scanned ?? raw.tier1_scanned_count ?? 0)
  const tier2 = Number(raw.tier2_deep ?? raw.tier2_analyzed_count ?? 0)
  const needsCheck = Number(raw.needs_check ?? raw.needs_check_count ?? 0)
  const disputed = Number(raw.disputed ?? raw.disputed_count ?? 0)
  const reserved = raw.reserved ?? raw.reserved_count
  const computedPending = Math.max(0, total - tier1 - tier2 - needsCheck - disputed)
  const pending = raw.pending_scan !== undefined ? Math.max(0, Number(raw.pending_scan)) : computedPending

  return {
    total_indexed: Math.max(0, total),
    tier1_scanned: Math.max(0, tier1),
    tier2_deep: Math.max(0, tier2),
    needs_check: Math.max(0, needsCheck),
    disputed: Math.max(0, disputed),
    pending_scan: pending,
    ...(reserved !== undefined ? { reserved: Math.max(0, Number(reserved)) } : {}),
  }
}

/**
 * Derive mutually exclusive progress counts from a scoped list of sources
 * (mirrors backend `get_question_source_progress` so chapter rows avoid N+1 fetches).
 */
export function computeProgressFromSources(
  sources: ReadonlyArray<QuestionSourceItem>,
): QuestionDistillationProgress {
  const active = sources.filter(src => src.is_active !== false)
  let tier1Scanned = 0
  let tier2Deep = 0
  let needsCheck = 0
  let disputed = 0
  let pendingScan = 0

  for (const src of active) {
    if (src.dispute_state === 'disputed') {
      disputed += 1
      continue
    }
    const t1Ready = src.tier1?.status === 'ready'
    const t1NeedsCheck = t1Ready && src.tier1?.usability_level === 'needs_check'
    if (t1NeedsCheck || (src.usability_level === 'needs_check' && !src.tier2_ready)) {
      needsCheck += 1
    } else if (src.tier2_ready) {
      tier2Deep += 1
    } else if (t1Ready) {
      tier1Scanned += 1
    } else {
      pendingScan += 1
    }
  }

  return {
    total_indexed: active.length,
    tier1_scanned: tier1Scanned,
    tier2_deep: tier2Deep,
    needs_check: needsCheck,
    disputed,
    pending_scan: pendingScan,
  }
}

export async function listQuestionSources(
  materialId: number,
  params: ListQuestionSourcesParams = {},
): Promise<QuestionSourcesResponse> {
  const query = new URLSearchParams()
  const chapterId = params.chapterId ?? params.chapter_id
  const includeInactive = params.includeInactive ?? params.include_inactive
  if (chapterId !== undefined && chapterId !== null) {
    query.set('chapter_id', String(chapterId))
  }
  if (includeInactive) {
    query.set('include_inactive', 'true')
  }
  const qs = query.toString()
  const url = `/api/question-distillation/materials/${materialId}/sources${qs ? `?${qs}` : ''}`
  const opts: ApiFetchOptions = params.quiet ? { quiet: true } : {}
  const data = await apiFetch<{
    material_id: number
    chapter_id: number | null
    progress?: RawQuestionDistillationProgress
    sources?: QuestionSourceItem[]
  }>(url, opts)
  return {
    material_id: data.material_id,
    chapter_id: data.chapter_id ?? null,
    progress: normalizeQuestionProgress(data.progress),
    sources: Array.isArray(data.sources) ? data.sources : [],
  }
}

export async function getQuestionDistillationProgress(
  materialId: number,
  chapterId?: number,
): Promise<QuestionDistillationProgress> {
  const data = await listQuestionSources(materialId, {
    chapterId: chapterId ?? null,
    quiet: true,
  })
  return data.progress
}

export async function syncQuestionSources(
  materialId: number,
  chapterId?: number,
  options: SyncQuestionSourcesOptions = {},
): Promise<SyncQuestionSourcesResponse> {
  const runTier1 = Boolean(options.run_tier1)
  const data = await apiFetch<{
    material_id: number
    chapter_id: number | null
    synced_count: number
    tier1_result: Record<string, unknown> | null
    progress?: RawQuestionDistillationProgress
  }>(`/api/question-distillation/materials/${materialId}/sync`, {
    method: 'POST',
    body: JSON.stringify({
      chapter_id: chapterId ?? null,
      source_kind: options.source_kind ?? null,
      run_tier1: runTier1,
      force_tier1: Boolean(options.force_tier1),
    }),
    timeoutMs: runTier1 ? 180_000 : 60_000,
    quiet: options.quiet,
  })
  return {
    material_id: data.material_id,
    chapter_id: data.chapter_id ?? null,
    synced_count: Number(data.synced_count ?? 0),
    tier1_result: data.tier1_result ?? null,
    progress: normalizeQuestionProgress(data.progress),
  }
}

export async function runTier1QuestionScan(
  materialId: number,
  chapterId?: number,
  options: { force?: boolean; source_kind?: string | null; quiet?: boolean } = {},
): Promise<SyncQuestionSourcesResponse> {
  return syncQuestionSources(materialId, chapterId, {
    source_kind: options.source_kind ?? null,
    run_tier1: true,
    force_tier1: Boolean(options.force),
    quiet: options.quiet,
  })
}

export async function getQuestionTier2Analysis(
  sourceId: number,
  options: { chapter_distillation_text?: string; force?: boolean } = {},
): Promise<QuestionTier2AnalysisResponse> {
  return apiFetch<QuestionTier2AnalysisResponse>(
    `/api/question-distillation/sources/${sourceId}/analyze`,
    {
      method: 'POST',
      body: JSON.stringify({
        chapter_distillation_text: options.chapter_distillation_text ?? '',
        force: Boolean(options.force),
      }),
      timeoutMs: 120_000,
    },
  )
}

export async function reportQuestionDispute(
  sourceId: number,
  payload: ReportQuestionDisputePayload,
): Promise<QuestionDisputeResponse> {
  return apiFetch<QuestionDisputeResponse>(
    `/api/question-distillation/sources/${sourceId}/dispute`,
    {
      method: 'POST',
      body: JSON.stringify({
        reason_code: payload.reason_code,
        note: payload.note ?? '',
        corrected_answer: payload.corrected_answer ?? null,
        alternative_solution: payload.alternative_solution ?? null,
      }),
    },
  )
}

export async function resolveQuestionDispute(
  sourceId: number,
  payload: ResolveQuestionDisputePayload,
): Promise<QuestionDisputeResponse> {
  const normalizedAction: ResolveDisputeAction =
    payload.action === 'update_answer' ? 'apply_correction' : payload.action
  return apiFetch<QuestionDisputeResponse>(
    `/api/question-distillation/sources/${sourceId}/dispute/resolve`,
    {
      method: 'POST',
      body: JSON.stringify({
        action: normalizedAction,
        corrected_answer: payload.corrected_answer ?? null,
        note: payload.note ?? '',
      }),
    },
  )
}

export async function planTargetedPractice(
  payload: PlanTargetedPracticePayload,
): Promise<TargetedPracticePlanResponse> {
  return apiFetch<TargetedPracticePlanResponse>(
    '/api/question-distillation/practice/plan',
    {
      method: 'POST',
      body: JSON.stringify(payload),
      timeoutMs: payload.generate_counterfactual ? 120_000 : 60_000,
    },
  )
}

/* ---------- P1 Exam Pattern Map & Behavior Summary ---------- */

export interface PatternMapSourceRef {
  question_source_id: number
  material_id: number
  material_title: string
  year: number | null
  item_no: string
  locator: string
  page_no: number | null
  stem_preview: string
}

export interface PatternMapExcludedYear {
  year: number | null
  material_id: number
  title: string
  reason: string
}

export interface ExamPatternGroup {
  pattern_key: string
  capability_tag: string
  typical_condition_flip: string
  appeared_years: number
  comparable_years: number
  year_coverage_label: string
  years: number[]
  exam_count: number
  textbook_count: number
  wrong_count: number
  personal_status: 'unpracticed' | 'needs_attention' | 'steady'
  representative_sources: PatternMapSourceRef[]
}

export type PatternMapCollectionMode = 'dated_exams' | 'practice_collection'

export interface ExamPatternMapResponse {
  scope_label: string
  comparable_years: number[]
  excluded_years: PatternMapExcludedYear[]
  total_exam_materials: number
  comparable_exam_materials: number
  total_practice_materials?: number
  has_year_dimension?: boolean
  collection_mode?: PatternMapCollectionMode
  patterns: ExamPatternGroup[]
  interleaving_available: boolean
}

export interface GetExamPatternMapParams {
  folderPath?: string | null
  folder_path?: string | null
  materialId?: number | null
  material_id?: number | null
  quiet?: boolean
}

export interface P1ProactiveSuggestion {
  eligible: boolean
  skill_key: string
  headline: string
  action_label: string
  evidence_count: number
  evidence_quotes: Array<{ root_id: string; quote: string; occurred_at: string }>
}

export interface P1ScaffoldHint {
  skill_key: string
  ui_hint_mode: 'line' | 'chip' | 'on_demand_only'
  hint_text: string
  on_demand_hints: string[]
  routine_reminders_paused: boolean
}

export interface P1RetestStatus {
  status: 'ready_48h' | 'too_early' | 'unknown'
  meets_48h_no_help: boolean
  elapsed_utc_hours: number | null
  badge_label: string
  then_summary: string | null
  now_summary: string | null
}

export interface P1ReportSignals {
  independent_completed: number
  independent_opportunities: number
  retest_48h_passed: number
  retest_48h_total: number
  novel_transfer_passed: number
  has_comparable_data: boolean
}

export interface P1BehaviorSummaryResponse {
  proactive_suggestion: P1ProactiveSuggestion | null
  scaffold_hint: P1ScaffoldHint | null
  retest_status: P1RetestStatus | null
  report_signals: P1ReportSignals
}

export type P1BehaviorFeedbackAction =
  | 'dismiss'
  | 'exclude_evidence'
  | 'narrow_scope'
  | 'opt_out_hint'
  | 'request_hint'

export interface P1BehaviorFeedbackPayload {
  action: P1BehaviorFeedbackAction
  skill_key: string
  evidence_root_id?: string
  note?: string
}

export interface P1BehaviorFeedbackResponse {
  ok?: boolean
  status?: string
  [key: string]: unknown
}

export async function getExamPatternMap(
  params: GetExamPatternMapParams = {},
): Promise<ExamPatternMapResponse> {
  const query = new URLSearchParams()
  const folderPath = params.folderPath ?? params.folder_path
  const materialId = params.materialId ?? params.material_id
  if (typeof folderPath === 'string' && folderPath.trim()) {
    query.set('folder_path', folderPath.trim())
  }
  if (typeof materialId === 'number' && Number.isFinite(materialId) && materialId > 0) {
    query.set('material_id', String(Math.round(materialId)))
  }
  const qs = query.toString()
  const url = `/api/question-distillation/p1/pattern-map${qs ? `?${qs}` : ''}`
  const opts: ApiFetchOptions = params.quiet ? { quiet: true } : {}
  const data = await apiFetch<Partial<ExamPatternMapResponse>>(url, opts)
  const comparableYears = Array.isArray(data?.comparable_years) ? data.comparable_years : []
  const hasYearDimension =
    typeof data?.has_year_dimension === 'boolean'
      ? data.has_year_dimension
      : comparableYears.length > 0
  const collectionMode: PatternMapCollectionMode =
    data?.collection_mode === 'dated_exams' || data?.collection_mode === 'practice_collection'
      ? data.collection_mode
      : hasYearDimension
        ? 'dated_exams'
        : 'practice_collection'
  const totalPracticeMaterials =
    typeof data?.total_practice_materials === 'number' && Number.isFinite(data.total_practice_materials)
      ? data.total_practice_materials
      : undefined
  return {
    scope_label: typeof data?.scope_label === 'string' ? data.scope_label : '',
    comparable_years: comparableYears,
    excluded_years: Array.isArray(data?.excluded_years) ? data.excluded_years : [],
    total_exam_materials: Number(data?.total_exam_materials ?? 0),
    comparable_exam_materials: Number(data?.comparable_exam_materials ?? 0),
    ...(totalPracticeMaterials !== undefined ? { total_practice_materials: totalPracticeMaterials } : {}),
    has_year_dimension: hasYearDimension,
    collection_mode: collectionMode,
    patterns: Array.isArray(data?.patterns) ? data.patterns : [],
    interleaving_available: Boolean(data?.interleaving_available),
  }
}

export async function getP1BehaviorSummary(
  params: { skillKey?: string | null; skill_key?: string | null; quiet?: boolean } = {},
): Promise<P1BehaviorSummaryResponse> {
  const query = new URLSearchParams()
  const skillKey = params.skillKey ?? params.skill_key
  if (typeof skillKey === 'string' && skillKey.trim()) {
    query.set('skill_key', skillKey.trim())
  }
  const qs = query.toString()
  const url = `/api/question-distillation/p1/behavior-summary${qs ? `?${qs}` : ''}`
  const opts: ApiFetchOptions = params.quiet ? { quiet: true } : {}
  const data = await apiFetch<Partial<P1BehaviorSummaryResponse>>(url, opts)
  const rawSignals = data?.report_signals
  return {
    proactive_suggestion: data?.proactive_suggestion ?? null,
    scaffold_hint: data?.scaffold_hint ?? null,
    retest_status: data?.retest_status ?? null,
    report_signals: {
      independent_completed: Number(rawSignals?.independent_completed ?? 0),
      independent_opportunities: Number(rawSignals?.independent_opportunities ?? 0),
      retest_48h_passed: Number(rawSignals?.retest_48h_passed ?? 0),
      retest_48h_total: Number(rawSignals?.retest_48h_total ?? 0),
      novel_transfer_passed: Number(rawSignals?.novel_transfer_passed ?? 0),
      has_comparable_data: Boolean(rawSignals?.has_comparable_data),
    },
  }
}

export async function submitP1BehaviorFeedback(
  payload: P1BehaviorFeedbackPayload,
): Promise<P1BehaviorFeedbackResponse> {
  return apiFetch<P1BehaviorFeedbackResponse>(
    '/api/question-distillation/p1/behavior-feedback',
    {
      method: 'POST',
      body: JSON.stringify({
        action: payload.action,
        skill_key: payload.skill_key,
        ...(payload.evidence_root_id ? { evidence_root_id: payload.evidence_root_id } : {}),
        ...(payload.note ? { note: payload.note } : {}),
      }),
    },
  )
}
