import { apiFetch, ApiRequestError } from '../../services/apiClient'
import { captureApiSession } from '../../services/sessionScope'
import type {
  OutputSubmissionInput, OutputEvalResult, OutputEvaluateInput,
} from '../../services/learningApi'

interface SavedAttempt {
  id: string
  hash: string
  done: boolean
  body: OutputSubmissionInput
  flow: 'submission'
}

interface SavedPilotAttempt {
  id: string
  hash: string
  done: boolean
  body: OutputEvaluateInput
  flow: 'evaluation'
}

async function attemptHash(parts: unknown): Promise<string> {
  const encoded = new TextEncoder().encode(JSON.stringify(parts))
  const digest = await crypto.subtle.digest('SHA-256', encoded)
  return Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join('')
}

/** Keep transport retries stable; revising an answer starts a fresh attempt. */
export async function submitEvaluationAttempt(body: OutputSubmissionInput): Promise<OutputEvalResult> {
  const scope = captureApiSession()
  const key = `mnemox.eval-attempt:${scope.userId}:${body.task_id}`
  const encoded = new TextEncoder().encode(JSON.stringify({
    output: body.output_text, rubric: body.rubric ?? '',
    session: body.study_session_id ?? null,
  }))
  const digest = await crypto.subtle.digest('SHA-256', encoded)
  const hash = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join('')
  scope.assertActive()
  let saved: SavedAttempt | null = null
  try { saved = JSON.parse(localStorage.getItem(key) ?? 'null') as SavedAttempt | null } catch { /* invalid stale cache */ }
  if (saved?.flow !== 'submission' || saved.done || saved.hash !== hash || !saved.id || saved.body?.task_id !== body.task_id) {
    saved = { id: crypto.randomUUID(), hash, done: false, body: { ...body }, flow: 'submission' }
    // Write before sending so failed storage cannot create an unrepeatable attempt.
    localStorage.setItem(key, JSON.stringify(saved))
  }
  // Retain the original task version when a response was lost and a later sync
  // already adopted the server's newer version. Receipt replay precedes version checks.
  const attempt = saved
  const finish = () => {
    // An older response cannot replace a revised answer that started meanwhile.
    try {
      const current = JSON.parse(localStorage.getItem(key) ?? 'null') as SavedAttempt | null
      if (current?.id === attempt.id) localStorage.setItem(key, JSON.stringify({ ...attempt, done: true }))
    } catch { /* A browser storage error cannot invalidate the server receipt. */ }
  }
  try {
    const result = await apiFetch<OutputEvalResult>('/api/learning/output-submissions', {
      method: 'POST', body: JSON.stringify({ ...attempt.body, attempt_id: attempt.id }),
      timeoutMs: 20_000, quiet: true,
    }, scope)
    scope.assertActive()
    if (result?.attempt_id !== attempt.id || result.task_id !== body.task_id || !result.evaluation_id
        || result.task?.id !== body.task_id || !result.task.sync_version || result.output_text !== body.output_text) {
      throw new ApiRequestError('Invalid submission receipt')
    }
    finish()
    return result
  } catch (error) {
    // A rejected precondition must not pin the old version forever. An
    // ambiguous timeout, on the other hand, always keeps the original UUID.
    if (error instanceof ApiRequestError && [400, 404, 409, 422].includes(error.status ?? 0)
      && error.code !== 'IDEMPOTENCY_KEY_IN_PROGRESS') finish()
    throw error
  }
}

/**
 * Pilot tasks use the authoritative evaluation endpoint (not advisory output
 * submissions) so a pass can complete the task and the boundary Q&As stay in
 * the evaluation receipt. Transport retries reuse the exact payload and UUID.
 */
export async function submitPilotEvaluationAttempt(body: OutputEvaluateInput): Promise<OutputEvalResult> {
  const scope = captureApiSession()
  const key = `mnemox.eval-attempt:${scope.userId}:${body.task_id}`
  const hash = await attemptHash({
    output: body.output_text, rubric: body.rubric ?? '',
    session: body.study_session_id ?? null,
    boundary: body.boundary_answers ?? null,
  })
  scope.assertActive()
  let saved: SavedPilotAttempt | null = null
  try { saved = JSON.parse(localStorage.getItem(key) ?? 'null') as SavedPilotAttempt | null } catch { /* invalid stale cache */ }
  if (saved?.flow !== 'evaluation' || saved.done || saved.hash !== hash || !saved.id || saved.body?.task_id !== body.task_id) {
    saved = { id: crypto.randomUUID(), hash, done: false, body: { ...body }, flow: 'evaluation' }
    localStorage.setItem(key, JSON.stringify(saved))
  }
  const attempt = saved
  const finish = () => {
    try {
      const current = JSON.parse(localStorage.getItem(key) ?? 'null') as SavedPilotAttempt | null
      if (current?.id === attempt.id) localStorage.setItem(key, JSON.stringify({ ...attempt, done: true }))
    } catch { /* A browser storage error cannot invalidate the server receipt. */ }
  }
  try {
    const result = await apiFetch<OutputEvalResult>('/api/learning/evaluate-output', {
      method: 'POST', body: JSON.stringify({ ...attempt.body, attempt_id: attempt.id }),
      timeoutMs: 90_000, quiet: true,
    }, scope)
    scope.assertActive()
    if (result?.attempt_id !== attempt.id || result.task_id !== body.task_id || !result.evaluation_id
        || result.task?.id !== body.task_id || !result.task.sync_version || result.output_text !== body.output_text) {
      throw new ApiRequestError('Invalid evaluation receipt')
    }
    finish()
    return result
  } catch (error) {
    if (error instanceof ApiRequestError && [400, 404, 409, 422].includes(error.status ?? 0)
      && error.code !== 'IDEMPOTENCY_KEY_IN_PROGRESS') finish()
    throw error
  }
}
