import { apiFetch } from '../../services/apiClient'
import { captureApiSession } from '../../services/sessionScope'
import type { OutputEvaluateInput, OutputEvalResult } from '../../services/learningApi'

interface SavedAttempt {
  id: string
  hash: string
  done: boolean
  body: OutputEvaluateInput
}

/** Keep transport retries stable; revising an answer starts a fresh attempt. */
export async function submitEvaluationAttempt(body: OutputEvaluateInput): Promise<OutputEvalResult> {
  const scope = captureApiSession()
  const key = `mnemox.eval-attempt:${scope.userId}:${body.task_id}`
  const encoded = new TextEncoder().encode(JSON.stringify({
    output: body.output_text, rubric: body.rubric ?? '',
    session: body.study_session_id ?? null, complete: body.mark_task_completed ?? false,
  }))
  const digest = await crypto.subtle.digest('SHA-256', encoded)
  const hash = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join('')
  scope.assertActive()
  let saved: SavedAttempt | null = null
  try { saved = JSON.parse(localStorage.getItem(key) ?? 'null') as SavedAttempt | null } catch { /* invalid stale cache */ }
  if (!saved || saved.done || saved.hash !== hash || !saved.id || !saved.body) {
    saved = { id: crypto.randomUUID(), hash, done: false, body: { ...body } }
    // Write before sending so failed storage cannot create an unrepeatable attempt.
    localStorage.setItem(key, JSON.stringify(saved))
  }
  // Retain the original task version when a response was lost and a later sync
  // already adopted the server's newer version. Receipt replay precedes version checks.
  const result = await apiFetch<OutputEvalResult>('/api/learning/evaluate-output', {
    method: 'POST', body: JSON.stringify({ ...saved.body, attempt_id: saved.id }),
  }, scope)
  scope.assertActive()
  // An older response cannot replace a revised answer that started meanwhile.
  const current = JSON.parse(localStorage.getItem(key) ?? 'null') as SavedAttempt | null
  if (current?.id === saved.id) localStorage.setItem(key, JSON.stringify({ ...saved, done: true }))
  return result
}
