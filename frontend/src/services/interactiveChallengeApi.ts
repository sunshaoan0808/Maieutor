import { apiFetch, ApiRequestError } from './apiClient'

export type ChallengeQuestionType = 'single_choice' | 'fill_blank' | 'ordering' | 'matching' | 'spot_error'

export interface ChallengeQuestionPayload {
  options?: string[]
  sentence?: string
  items?: string[]
  left?: string[]
  right?: string[]
  sentences?: string[]
}

export interface ChallengeQuestion {
  index: number
  type: ChallengeQuestionType
  prompt: string
  payload: ChallengeQuestionPayload
  state: 'unanswered' | 'retry' | 'completed'
  attempts: number
}

export interface ChallengeResult {
  index: number
  attempts: number
  completed: boolean
  correct: boolean | null
  score: number | null
  hint: string | null
  user_answer: string | null
  reference_answer: string | null
  explanation: string | null
  source_quote: string | null
  concept_id: number | null
  wrong_question_id: number | null
  self_reported_unknown?: boolean
}

export interface ChallengeSummary {
  score: number
  correct_count: number
  total: number
  mastery_before: number | null
  mastery_after: number | null
  mastery_reason: string | null
  mastery: unknown
  next_review_at: string | null
  wrong_question_ids: Record<string, number>
}

export interface ChallengeAttempt {
  id: number
  attempt_id: string
  chapter_id: number
  chapter_title: string
  study_session_id: number | null
  status: 'generating' | 'generation_failed' | 'ready' | 'completed'
  error_code: string | null
  questions: ChallengeQuestion[]
  results: ChallengeResult[]
  progress: { answered: number; total: number }
  summary: ChallengeSummary | null
}

export interface ChallengeAnswerResponse {
  feedback: ChallengeResult
  attempt: ChallengeAttempt
}

export async function startInteractiveChallenge(
  chapterId: number,
  attemptId: string,
  studySessionId?: number | null,
): Promise<ChallengeAttempt> {
  try {
    return await apiFetch<ChallengeAttempt>(`/api/quiz/chapters/${chapterId}/challenge`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ attempt_id: attemptId, study_session_id: studySessionId ?? null }),
    })
  } catch (error) {
    // A failed model call still returns the persisted attempt for recovery.
    if (error instanceof ApiRequestError && error.status === 503 && error.body) {
      let parsed: unknown
      try {
        parsed = JSON.parse(error.body)
      } catch {
        throw error
      }
      if (parsed && typeof parsed === 'object') return parsed as ChallengeAttempt
    }
    throw error
  }
}

export const getInteractiveChallenge = (challengeId: number) =>
  apiFetch<ChallengeAttempt>(`/api/quiz/challenges/${challengeId}`)

export interface ChallengeWrongSaveResponse {
  saved: boolean
  already_saved: boolean
  wrong_question_id: number
  question_id: number
}

export const answerInteractiveChallenge = (
  challengeId: number,
  index: number,
  answer: string,
  unknown = false,
) =>
  apiFetch<ChallengeAnswerResponse>(`/api/quiz/challenges/${challengeId}/answer`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(unknown ? { index, unknown: true } : { index, answer }),
  })

export const saveInteractiveChallengeWrong = (challengeId: number, index: number) =>
  apiFetch<ChallengeWrongSaveResponse>(`/api/quiz/challenges/${challengeId}/wrong-question`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ index }),
  })
