import { captureApiSession } from '../../services/sessionScope'
import type {
  OutputEvaluateInput, PilotBoundaryQuestion,
} from '../../services/learningApi'

export const DEFAULT_RUBRIC = '准确性、结构清晰、覆盖关键点、可复述性'

export interface EvaluationDraft {
  output_text: string
  rubric: string
  study_session_id?: number
  pending_attempt_id?: string
  pilot_boundary_questions?: PilotBoundaryQuestion[]
  pilot_boundary_answers?: Record<string, string>
  pilot_case_elements?: Record<string, string>
}
const draftKey = (uid: number | null, taskId: number) => `mnemox.eval-draft:${uid}:${taskId}`

function matchesDraft(body: OutputEvaluateInput, draft: Partial<EvaluationDraft>) {
  return body.output_text === draft.output_text && body.study_session_id === draft.study_session_id
    && body.rubric === (draft.rubric?.trim() || DEFAULT_RUBRIC)
}

function readCached(key: string) {
  try { return JSON.parse(localStorage.getItem(key) ?? 'null') } catch { return null }
}

export function readEvaluationDraft(taskId: number): EvaluationDraft | null {
  try {
    const scope = captureApiSession()
    const draft = readCached(draftKey(scope.userId, taskId))
    const pending = readCached(`mnemox.eval-attempt:${scope.userId}:${taskId}`)
    const original = !pending?.done && pending?.body?.task_id === taskId ? pending.body : null
    const value: Partial<OutputEvaluateInput> | null = draft ?? original
    if (!value || typeof value.output_text !== 'string' || typeof value.rubric !== 'string') return null
    // Oversized drafts are recoverable. Only the submit action rejects them.
    const sameAttempt = original && pending.flow === 'submission' && matchesDraft(original, value)
    const extended = value as Partial<EvaluationDraft>
    const pilot_boundary_questions = Array.isArray(extended.pilot_boundary_questions)
      ? extended.pilot_boundary_questions.filter(item => item && typeof item.boundary_type === 'string'
        && typeof item.question === 'string').map(item => ({
          boundary_type: item.boundary_type, label: typeof item.label === 'string' ? item.label : item.boundary_type,
          question: item.question, source_hint: typeof item.source_hint === 'string' ? item.source_hint : null,
        }))
      : undefined
    const pilot_boundary_answers = extended.pilot_boundary_answers && typeof extended.pilot_boundary_answers === 'object'
      && !Array.isArray(extended.pilot_boundary_answers)
      ? Object.fromEntries(Object.entries(extended.pilot_boundary_answers).filter(([, answer]) => typeof answer === 'string'))
      : undefined
    const pilot_case_elements = extended.pilot_case_elements && typeof extended.pilot_case_elements === 'object'
      && !Array.isArray(extended.pilot_case_elements)
      ? Object.fromEntries(Object.entries(extended.pilot_case_elements).filter(([, answer]) => typeof answer === 'string'))
      : undefined
    return { output_text: value.output_text, rubric: value.rubric,
      ...(sameAttempt ? {pending_attempt_id: pending.id} : {}),
      ...(pilot_boundary_questions?.length ? { pilot_boundary_questions } : {}),
      ...(pilot_boundary_answers && Object.keys(pilot_boundary_answers).length ? { pilot_boundary_answers } : {}),
      ...(pilot_case_elements && Object.keys(pilot_case_elements).length ? { pilot_case_elements } : {}),
      study_session_id: typeof value.study_session_id === 'number' ? value.study_session_id : undefined }
  } catch { return null }
}

export function saveEvaluationDraft(taskId: number, draft: EvaluationDraft): boolean {
  try {
    const scope = captureApiSession()
    localStorage.setItem(draftKey(scope.userId, taskId), JSON.stringify(draft))
    return true
  } catch { return false }
}

export function clearEvaluationDraft(taskId: number, confirmedId?: string | null) {
  try {
    const { userId } = captureApiSession()
    const key = `mnemox.eval-attempt:${userId}:${taskId}`
    if (confirmedId) {
      const pending = JSON.parse(localStorage.getItem(key) ?? 'null')
      // A different tab may already have acknowledged this attempt and started
      // a new draft. Without the old pending marker, that draft is not ours to clear.
      if (!pending || pending.id !== confirmedId) return
      const draft = JSON.parse(localStorage.getItem(draftKey(userId, taskId)) ?? 'null')
      localStorage.removeItem(key)
      // Another tab may already be drafting the next version.
      if (draft && pending?.body && !matchesDraft(pending.body, draft)) return
    }
    localStorage.removeItem(draftKey(userId, taskId))
  } catch { /* server result remains saved */ }
}
