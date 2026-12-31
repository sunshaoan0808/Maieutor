import { apiFetch } from './apiClient'

/*
 * Knowledge graph: concepts as nodes, reviewed relations as edges.
 * GET /api/concepts/graph serves both the global view and a local view
 * centred on one concept (focus_id + depth); the node/edge shape is the same.
 */

export type ReviewStatus = 'pending' | 'confirmed' | 'rejected'
export type EdgeType = 'prerequisite_of' | 'part_of' | 'related_to' | 'example_of' | 'contradicts'

export interface GraphNode {
  id: number
  name: string
  description?: string | null
  /** 0–100 */
  mastery: number
  mastery_source: string
  has_evidence: boolean
  confidence: number
  forgetting_risk: number | null
  review_status: ReviewStatus
  source: string
  /** target_type → count: chapter, material, note, question, wrong_question, anki_card */
  link_counts: Record<string, number>
  /** Connections across the whole graph, independent of the current view. */
  degree: number
  material_ids: number[]
  /** Hops from the focus concept in a local view; null in the global view. */
  hops: number | null
}

export interface GraphEdge {
  id: number
  from: number
  to: number
  type: EdgeType | string
  confidence: number
  review_status: ReviewStatus
  source: string
}

export interface GraphMaterial {
  id: number
  title: string
  concept_count: number
}

export interface ConceptGraph {
  nodes: GraphNode[]
  edges: GraphEdge[]
  materials: GraphMaterial[]
  focus_id: number | null
  depth: number | null
  material_id: number | null
  total_concepts: number
  truncated: boolean
}

export interface GraphQuery {
  focusId?: number | null
  depth?: number
  materialId?: number | null
  limit?: number
}

export function graphQueryString(q: GraphQuery = {}): string {
  const params = new URLSearchParams()
  params.set('limit', String(q.limit ?? 600))
  if (q.focusId) {
    params.set('focus_id', String(q.focusId))
    params.set('depth', String(q.depth ?? 1))
  }
  if (q.materialId) params.set('material_id', String(q.materialId))
  return params.toString()
}

export async function getConceptGraph(q: GraphQuery = {}): Promise<ConceptGraph> {
  return apiFetch<ConceptGraph>(`/api/concepts/graph?${graphQueryString(q)}`)
}

export async function createConceptEdge(body: {
  from_concept_id: number
  to_concept_id: number
  edge_type: EdgeType
}): Promise<{ id: number; review_status: ReviewStatus; restored: boolean }> {
  return apiFetch('/api/concepts/edges', { method: 'POST', body: JSON.stringify(body) })
}

export async function reviewConceptEdge(
  edgeId: number,
  reviewStatus: 'confirmed' | 'rejected',
): Promise<{ id: number; review_status: ReviewStatus }> {
  return apiFetch(`/api/concepts/edges/${edgeId}/review`, {
    method: 'POST',
    body: JSON.stringify({ review_status: reviewStatus }),
  })
}

export async function batchReviewConcepts(body: {
  action: 'reject' | 'confirm' | 'delete'
  scope?: 'selected' | 'all_pending'
  concept_ids?: number[]
  material_id?: number | null
}): Promise<{ action: string; affected_count: number; concept_ids: number[] }> {
  return apiFetch('/api/concepts/batch-review', {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export interface ConceptAITriageResult {
  status: 'completed' | 'partial' | 'rule_only' | 'failed'
  ai_used: boolean
  scanned: number
  rule_rejected: number
  ai_confirmed: number
  ai_rejected: number
  uncertain: number
  remaining_pending: number
  confirmed_ids: number[]
  rejected_ids: number[]
  message?: string
}

export interface ConceptAITriageStatus {
  status: 'idle' | 'queued' | 'running' | 'completed' | 'partial' | 'rule_only' | 'failed' | 'cancelled'
  job_id: string | null
  phase: 'idle' | 'queued' | 'rule_sweep' | 'ai_review' | 'completed' | 'rule_only' | 'failed' | 'cancelled'
  total_pending_initial: number
  total_ai_targets: number
  processed_ai: number
  percent: number
  completed_batches: number
  total_batches: number
  rule_rejected: number
  ai_confirmed: number
  ai_rejected: number
  uncertain: number
  remaining_pending: number
  estimated_seconds_remaining: number | null
  message?: string | null
  started_at?: string | null
  updated_at?: string | null
  finished_at?: string | null
}

export async function aiTriageConcepts(body: {
  material_id?: number | null
  limit?: number
} = {}): Promise<ConceptAITriageResult> {
  return apiFetch('/api/concepts/ai-triage', {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export async function startConceptAiTriage(body: {
  material_id?: number | null
} = {}): Promise<ConceptAITriageStatus> {
  return apiFetch('/api/concepts/ai-triage/start', {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export async function getConceptAiTriageStatus(
  materialId?: number | null,
): Promise<ConceptAITriageStatus> {
  const qs = materialId != null ? `?material_id=${encodeURIComponent(String(materialId))}` : ''
  return apiFetch(`/api/concepts/ai-triage/status${qs}`, {
    quiet: true,
  })
}

export async function cancelConceptAiTriage(): Promise<ConceptAITriageStatus> {
  return apiFetch('/api/concepts/ai-triage/cancel', {
    method: 'POST',
  })
}
