import { captureApiSession } from '../../services/sessionScope'
import type { OutputEvaluateInput } from '../../services/learningApi'

export interface EvaluationDraft {
  output_text: string
  rubric: string
  study_session_id?: number
}
const draftKey = (uid: number | null, taskId: number) => `mnemox.eval-draft:${uid}:${taskId}`

export function readEvaluationDraft(taskId: number): EvaluationDraft | null {
  try {
    const scope = captureApiSession()
    const draft = JSON.parse(localStorage.getItem(draftKey(scope.userId, taskId)) ?? 'null')
    const pending = JSON.parse(localStorage.getItem(`mnemox.eval-attempt:${scope.userId}:${taskId}`) ?? 'null')
    const value: Partial<OutputEvaluateInput> | null = draft ?? (!pending?.done ? pending?.body : null)
    if (!value || typeof value.output_text !== 'string' || typeof value.rubric !== 'string') return null
    if (value.output_text.length > 5000 || value.rubric.length > 1000) return null
    return { output_text: value.output_text, rubric: value.rubric,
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

export function clearEvaluationDraft(taskId: number) {
  try { localStorage.removeItem(draftKey(captureApiSession().userId, taskId)) } catch { /* server result remains saved */ }
}
