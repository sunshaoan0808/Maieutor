import { apiFetch } from './apiClient'

export type RoadmapStatus = 'needs_diagnosis' | 'not_started' | 'learning' | 'needs_validation' | 'mastered'

export interface RoadmapEvidence {
  id: number
  category: 'direct' | 'indirect' | 'manual' | 'legacy'
  kind: string
  dimension: string | null
  score: number
  reliability: number
  source_type: string
  source_id: string | null
  source_event_id: number | null
  observed_at: string | null
  independent: boolean
  hint_free: boolean
  provenance: 'existing_learner_evidence'
}

export interface RoadmapNode {
  key: string
  title: string
  status: RoadmapStatus
  status_label: string
  required: boolean
  why: string
  status_reason: string
  assessment_criteria: string
  evidence_title?: string
  source_ref?: { material_id: number; chapter_id: number; version: string }
  source_current?: boolean
  action: { label: string; path: string }
  material_chapter?: {
    material_id: number
    material_title: string
    chapter_id: number
    chapter_title: string
  } | null
  suggested_prerequisites: string[]
  confirmed_prerequisites: string[]
  blocked: boolean
  dependency_warning: boolean
  review_due: boolean
  visual?: {
    study_phase: 'needs_diagnosis' | 'not_started' | 'learning' | 'practiced' | 'studied'
    mastery_tier: 'unverified' | 'needs_validation' | 'consolidated'
    review_freshness: 'due' | 'not_due_or_unknown'
    has_due_review: boolean
    source: string
  }
  concept_ids: number[]
  dimensions: Record<string, { label: string; direct_count: number }>
  evidence: RoadmapEvidence[]
  evidence_counts: { direct: number; indirect_or_manual: number; independent_high_confidence: number }
  task_count: number
  diagnostic_evidence?: {
    run_id: number | null
    answer_event_id: number | null
    verdict: 'correct' | 'partial' | 'incorrect' | 'unverified' | null
    score: number | null
    reliability: number | null
    feedback: string | null
    dimension: string | null
    hint_used: boolean | null
  }
}

export interface RoadmapStage {
  key: string
  title: string
  objective: string
  exit_criteria: string
  status: RoadmapStatus
  nodes: RoadmapNode[]
}

export interface LearningRoadmap {
  read_only: true
  template_version: string
  generated_at: string
  direction: {
    key: 'ai_application' | 'english' | 'solder_reliability' | 'general'
    title: string
    kind: 'curated_pilot' | 'conservative_fallback' | 'skill_chain' | 'material_outline' | 'coach_curriculum' | 'confirmed'
    is_preview: boolean
    reason: string
  }
  goal: { id: number; title: string } | null
  goal_options: Array<{ id: number; title: string; direction_key: string }>
  stages: RoadmapStage[]
  summary: {
    required_total: number
    mastered: number
    with_direct_evidence: number
    current_stage_key: string | null
    next_node_key: string | null
    mastered_definition: string
    progress_denominator: string
  }
  limitations: string[]
  confirmed?: boolean
  active_version?: {
    id: number
    version: number
    direction_key: string
    confirmed_at: string | null
    auto_shift_unlocked: boolean
  } | null
}

export type RoadmapChoice = 'auto' | `goal:${number}`

export function roadmapQuery(choice: RoadmapChoice) {
  const params = new URLSearchParams()
  if (choice.startsWith('goal:')) params.set('goal_id', choice.slice('goal:'.length))
  else params.set('direction_key', choice)
  return `/api/learning-roadmaps/current?${params.toString()}`
}

export async function getLearningRoadmap(choice: RoadmapChoice = 'auto', goalId?: number): Promise<LearningRoadmap> {
  const base = roadmapQuery(choice)
  const url = goalId ? base + (base.includes('?') ? '&' : '?') + 'goal_id=' + goalId : base
  return apiFetch<LearningRoadmap>(url)
}


export interface RoadmapDiagnostic {
  id: number
  goal_id: number
  goal_title: string | null
  conversation_id: number | null
  status: 'active' | 'completed' | 'cancelled'
  direction_key: 'ai_application' | 'english' | 'solder_reliability' | 'general'
  coverage: Record<string, unknown>
  progress: { answered: number; asked: number; total: number }
  revision: number
  prompt_version: string
  started_at: string
  finished_at: string | null
}

export interface RoadmapDiagnosticQuestion {
  done: boolean
  node_key?: string
  stage_key?: string
  stage_title?: string
  node_title?: string
  question?: string
  rubric?: string
  dimension?: string
  generated_by?: string
  progress?: { answered: number; asked: number; total: number }
}

export interface RoadmapDiagnosticAnswer {
  created: boolean
  node_key: string
  evaluation: {
    verdict: 'correct' | 'partial' | 'incorrect' | 'unverified'
    score: number | null
    feedback: string
    reliability: number
    graded_by: string
  } | null
  evidence_recorded?: boolean
  progress: { answered: number; asked: number; total: number }
}

export interface RoadmapDraft {
  id: number
  goal_id: number
  diagnostic_run_id: number | null
  base_version_id: number | null
  version: number
  status: 'draft' | 'active' | 'archived' | 'dismissed' | 'superseded'
  direction_key: string
  target_level: string | null
  template_version: string
  generation_reason: string
  preview_hash: string
  content_hash: string
  ai_summary: string | null
  auto_shift_unlocked: boolean
  revision: number
  created_at: string
  confirmed_at: string | null
  route: {
    direction: LearningRoadmap['direction']
    stages: RoadmapStage[]
    summary: LearningRoadmap['summary']
    limitations: string[]
  }
  diff: {
    direction_changed: boolean
    from_direction: string | null
    to_direction: string | null
    added_node_keys: string[]
    removed_node_keys: string[]
    order_changed: boolean
  } | null
}

export async function startRoadmapDiagnostic(
  goalId: number,
  directionKey: 'auto' | 'ai_application' | 'english' | 'solder_reliability' | 'general' = 'auto',
): Promise<RoadmapDiagnostic> {
  return apiFetch<RoadmapDiagnostic>('/api/learning-roadmaps/diagnostics', {
    method: 'POST',
    body: JSON.stringify({ goal_id: goalId, direction_key: directionKey }),
  })
}

export async function nextRoadmapDiagnosticQuestion(runId: number): Promise<RoadmapDiagnosticQuestion> {
  return apiFetch<RoadmapDiagnosticQuestion>(`/api/learning-roadmaps/diagnostics/${runId}/question`, {
    method: 'POST',
  })
}

export async function submitRoadmapDiagnosticAnswer(
  runId: number,
  payload: { node_key: string; answer: string; hint_used: boolean; client_answer_id: string },
): Promise<RoadmapDiagnosticAnswer> {
  return apiFetch<RoadmapDiagnosticAnswer>(`/api/learning-roadmaps/diagnostics/${runId}/answers`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export async function completeRoadmapDiagnostic(runId: number): Promise<RoadmapDiagnostic> {
  return apiFetch<RoadmapDiagnostic>(`/api/learning-roadmaps/diagnostics/${runId}/complete`, {
    method: 'POST',
  })
}

export async function createRoadmapDraft(payload: {
  goal_id: number
  diagnostic_run_id?: number | null
  direction_key?: 'auto' | 'ai_application' | 'english' | 'solder_reliability' | 'general'
  use_ai_summary?: boolean
}): Promise<RoadmapDraft> {
  return apiFetch<RoadmapDraft>('/api/learning-roadmaps/drafts', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export async function confirmRoadmapDraft(
  draftId: number,
  payload: {
    expected_revision: number
    preview_hash: string
    auto_shift_unlocked: boolean
    direction_change_acknowledged: boolean
  },
): Promise<RoadmapDraft> {
  return apiFetch<RoadmapDraft>(`/api/learning-roadmaps/drafts/${draftId}/confirm`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export async function dismissRoadmapDraft(draftId: number): Promise<RoadmapDraft> {
  return apiFetch<RoadmapDraft>(`/api/learning-roadmaps/drafts/${draftId}/dismiss`, {
    method: 'POST',
  })
}

export type RoadmapCanvasOperation =
  | { action: 'stage_add'; title: string; first_node_title?: string; index?: number }
  | { action: 'stage_edit'; stage_key: string; title?: string; objective?: string; exit_criteria?: string }
  | { action: 'stage_remove' | 'stage_move'; stage_key: string; index?: number }
  | { action: 'node_add'; stage_key: string; title: string }
  | { action: 'node_edit'; node_key: string; title?: string; why?: string; assessment_criteria?: string; required?: boolean }
  | { action: 'node_remove'; node_key: string }
  | { action: 'node_move'; node_key: string; target_stage_key: string; index?: number }

export async function importRoadmapCanvas(
  goalId: number, outline: string,
  directionKey: 'auto' | 'ai_application' | 'english' | 'solder_reliability' | 'general' = 'auto',
  useAiParse = false,
): Promise<RoadmapDraft> {
  return apiFetch<RoadmapDraft>('/api/learning-roadmaps/drafts/import', {
    method: 'POST',
    body: JSON.stringify({ goal_id: goalId, outline, direction_key: directionKey, use_ai_parse: useAiParse }),
  })
}

export type RoadmapNodeSuggestion = {
  draft_id: number; revision: number; node_key: string; reason: string; applied: false
} & (
  | { status: 'suggested'; suggested: Pick<RoadmapNode, 'title' | 'why' | 'assessment_criteria'> }
  | { status: 'not_generated' | 'unchanged'; suggested: null }
)

export async function suggestRoadmapNodeEdit(
  draftId: number, revision: number, nodeKey: string, instruction: string,
): Promise<RoadmapNodeSuggestion> {
  return apiFetch('/api/learning-roadmaps/drafts/' + draftId + '/suggest-node', {
    method: 'POST', body: JSON.stringify({ expected_revision: revision, node_key: nodeKey, instruction }),
  })
}

export async function getPendingRoadmapDraft(goalId: number): Promise<RoadmapDraft | null> {
  return apiFetch<RoadmapDraft | null>('/api/learning-roadmaps/drafts/pending?goal_id=' + goalId)
}

export async function getRoadmapDraft(draftId: number): Promise<RoadmapDraft> {
  return apiFetch<RoadmapDraft>('/api/learning-roadmaps/drafts/' + draftId)
}

export async function editRoadmapCanvas(
  draftId: number, expectedRevision: number, operation: RoadmapCanvasOperation,
): Promise<RoadmapDraft> {
  return apiFetch<RoadmapDraft>('/api/learning-roadmaps/drafts/' + draftId + '/canvas', {
    method: 'PATCH',
    body: JSON.stringify({ expected_revision: expectedRevision, operation }),
  })
}
