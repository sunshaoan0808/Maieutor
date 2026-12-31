import { apiFetch, ApiRequestError } from './apiClient'
import type { ChapterProgressSnapshot, FeedbackComparison } from './learningApi'
import type { P1ScaffoldHint } from './questionDistillationApi'

export interface ChapterQuizQuestion {
  index: number
  question: string
  question_source_id?: number | null
  parent_source_id?: number | null
  is_variant?: boolean
  goal?: string | null
  changed_conditions?: string[]
  kept_conditions?: string[]
  expected_shift?: string | null
  grading_mode?: string | null
  dispute_state?: string | null
  dispute_note?: string | null
  scaffold_hint?: P1ScaffoldHint | null
}

export interface ChapterQuizItem {
  index: number
  question: string
  user_answer: string
  reference_answer: string
  explanation: string
  verdict: 'correct' | 'partial' | 'wrong'
  score: number
  concept_id: number | null
  question_source_id?: number | null
  parent_source_id?: number | null
  is_variant?: boolean
  goal?: string | null
  changed_conditions?: string[]
  kept_conditions?: string[]
  expected_shift?: string | null
  grading_mode?: string | null
  dispute_state?: string | null
  dispute_note?: string | null
}
export interface ChapterQuiz {
  id: number
  attempt_id: string
  chapter_id: number
  study_session_id: number | null
  chapter_title: string
  status: 'generating' | 'generation_failed' | 'ready' | 'grading' | 'grading_failed' | 'completed'
  questions: ChapterQuizQuestion[]
  answers: Record<string, string>
  score: number | null
  error_code: string | null
  wrong_question_ids: Record<string, number>
  next_review_at: string | null
  focus_concepts?: Array<{id: number; name: string}>
  result: null | {
    comparison?: FeedbackComparison | null
    score: number
    feedback: string
    items: ChapterQuizItem[]
    mastery_before: number | null
    mastery_after: number | null
    mastery_reason: string | null
    mastery: {coverage: number; confidence: number; observed_concepts: number; total_concepts: number; model_version: string}
    next_steps: Array<{index: number; concept_id: number | null; question: string; reference_answer: string}>
    progress_before?: ChapterProgressSnapshot | null
    progress_after?: ChapterProgressSnapshot | null
  }
}
async function send(path: string, body: unknown, method = 'POST') {
  try {
    return await apiFetch<ChapterQuiz>(path, {method, headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)})
  } catch (error) {
    // A failed model call still returns the persisted attempt for recovery.
    if (error instanceof ApiRequestError && error.status === 503 && error.body) {
      let value: ChapterQuiz | null = null
      try { value = JSON.parse(error.body) } catch { /* a generic outage is not a quiz attempt */ }
      if (value?.id && ['generation_failed', 'grading_failed'].includes(value.status)) return value
    }
    throw error
  }
}
export const startChapterQuiz = (chapterId: number, attemptId: string, studySessionId?: number | null) =>
  send(`/api/quiz/chapters/${chapterId}/start`, {attempt_id: attemptId, study_session_id: studySessionId ?? null})
export const getChapterQuiz = (id: number) => apiFetch<ChapterQuiz>(`/api/quiz/attempts/${id}`)
export const saveChapterQuizAnswers = (id: number, answers: Record<string, string>) =>
  send(`/api/quiz/attempts/${id}/answers`, {answers}, 'PUT')
export const submitChapterQuiz = (id: number, answers: Record<string, string>) =>
  send(`/api/quiz/attempts/${id}/submit`, {answers})
export const addChapterQuizMistakes = (id: number, indexes: number[]) =>
  send(`/api/quiz/attempts/${id}/wrong-questions`, {indexes})

export async function getLatestChapterQuiz(chapterId: number): Promise<ChapterQuiz | null> {
  const result = await apiFetch<{attempt: ChapterQuiz | null}>(`/api/quiz/chapters/${chapterId}/latest`)
  return result.attempt
}
