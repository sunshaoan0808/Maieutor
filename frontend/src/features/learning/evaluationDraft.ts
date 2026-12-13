import { captureApiSession } from '../../services/sessionScope'
import type { OutputEvaluateInput } from '../../services/learningApi'

export const DEFAULT_RUBRIC = '准确性、结构清晰、覆盖关键点、可复述性'

export interface EvaluationDraft {
  output_text: string
  rubric: string
  study_session_id?: number
  pending_attempt_id?: string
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
    return { output_text: value.output_text, rubric: value.rubric,
      ...(sameAttempt ? {pending_attempt_id: pending.id} : {}),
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
