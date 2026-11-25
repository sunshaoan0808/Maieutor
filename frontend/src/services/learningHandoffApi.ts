import { apiFetch } from './apiClient'

export type HandoffEvidence = { kind: 'note' | 'anki_card' | 'concept' | 'task' | 'evaluation' | 'session' | 'roadmap'; id: number }
export interface HandoffContent {
  stage: string
  teaching_round: number | null
  next_lesson: string
  completed: string[]
  pending_verification: string[]
  next_step: string
  evidence_refs: HandoffEvidence[]
}
export interface SavedHandoff extends HandoffContent { id: number; goal_id: number; study_date: string; version: number }
export interface HandoffDraft { study_date: string; expected_version: number; draft: HandoffContent }
export function latestHandoff(goalId: number) {
  return apiFetch<{ status: string; handoff: SavedHandoff | null }>('/api/learning/handoffs?goal_id=' + goalId)
}
export function getHandoffDraft(goalId: number) {
  return apiFetch<HandoffDraft>('/api/learning/handoffs/draft?goal_id=' + goalId)
}
export function saveHandoff(goalId: number, day: string, version: number, card: HandoffContent) {
  return apiFetch<{ status: string; handoff: SavedHandoff }>('/api/learning/handoffs', {
    method: 'POST', body: JSON.stringify({ goal_id: goalId, study_date: day, expected_version: version, card }),
  })
}
