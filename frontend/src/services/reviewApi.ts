import { apiFetch } from './apiClient'
import { beginReviewAttempt, submitReviewAttempt, pendingReviewAttempt } from './reviewAttempt'
import { tr } from '../i18n'

export type HonestReviewStatus =
  | 'independent_mastered'
  | 'assisted_correct'
  | 'pending_independent_retest'
  | 'self_rated'
  | 'assisted'
  | 'unverified'

export interface ReviewHelp {
  used_hint?: boolean | null
  answer_revealed_before_attempt?: boolean
}

export interface ConceptLineageNode {
  id?: number | null
  name: string
  relation_type?: 'prerequisite' | 'next' | 'related' | string
  relation_hint?: string
  description?: string
}

export interface ConceptLineage {
  current: {
    id?: number | null
    name: string
    description?: string
  }
  prerequisites: ConceptLineageNode[]
  related_or_next: ConceptLineageNode[]
  lineage_prompt?: string
}

export interface VariantReviewQuestion {
  id: number
  type: 'choice' | 'short_answer' | 'fill_blank'
  question: string
  options?: string[] | null
  correct_answer?: string | null
  reference_answer?: string | null
  explanation?: string | null
  hint?: string | null
  is_variant?: boolean
  original_question_excerpt?: string | null
}

export interface ReviewTaskItem extends ReviewHelp {
  task_id: number
  item_type: 'question' | 'chapter' | string
  item_id: number
  scheduled_date?: string | null
  interval_days?: number | null
  ease_factor?: number | null
  repetitions?: number | null
  status?: string | null
  content: string
  chapter_title: string
  mastery_status: 'not_mastered' | 'partial' | 'mastered' | null
  honest_status?: HonestReviewStatus | string | null
  honest_status_label?: string | null
  wrong_count: number
  review_count: number
  chapter_mastery_level?: number | null
  mastery_status_before?: string | null
  mastery_status_after?: string | null
  progress_before?: import('./learningApi').ChapterProgressSnapshot | null
  progress_after?: import('./learningApi').ChapterProgressSnapshot | null
  retest_status?: import('./questionDistillationApi').P1RetestStatus | null
  last_wrong_at?: string | null
  next_review_at?: string | null
}

export async function listReviewTasks(
  scope: 'due' | 'all' = 'due',
  itemType: 'all' | 'question' | 'chapter' = 'all'
): Promise<ReviewTaskItem[]> {
  return await apiFetch<ReviewTaskItem[]>(`/api/review/tasks?scope=${scope}&item_type=${itemType}`)
}

/** Call when the learner opens a review task; an unconfirmed earlier attempt is kept for retry. */
export function beginReviewTask(taskId: number) {
  beginReviewAttempt(`/api/review/tasks/${taskId}/complete`)
  beginReviewAttempt(`/api/review/${taskId}/submit`)
}

export async function completeReviewTask(
  taskId: number,
  quality: number,
  coachActionAttemptId?: string | null,
  userAnswer?: string,
  options?: ReviewHelp & { lineage_explanation?: string; expected_due_at?: string | null; chapter_rating?: boolean },
): Promise<ReviewTaskItem | null> {
  return submitReviewAttempt<ReviewTaskItem>(`/api/review/tasks/${taskId}/complete`, {
    quality,
    coach_action_attempt_id: coachActionAttemptId ?? null,
    user_answer: userAnswer?.slice(0, 500) ?? null,
    used_hint: options?.used_hint,
    answer_revealed_before_attempt: options?.answer_revealed_before_attempt,
    expected_due_at: options?.expected_due_at ?? undefined,
    ...(options?.lineage_explanation ? { lineage_explanation: options.lineage_explanation.slice(0, 600) } : {}),
  }, options?.chapter_rating ? 'chapter_rating' : undefined)
}

export async function skipReviewTask(taskId: number): Promise<boolean> {
  try {
    await apiFetch(`/api/review/tasks/${taskId}/skip`, { method: 'POST' })
    return true
  } catch {
    return false
  }
}

export async function deleteReviewTask(taskId: number): Promise<boolean> {
  try {
    await apiFetch(`/api/review/tasks/${taskId}`, { method: 'DELETE' })
    return true
  } catch {
    return false
  }
}

export async function getDueReviewCount(): Promise<number> {
  const data = await apiFetch<{ due_count: number }>('/api/review/due-count')
  return data.due_count ?? 0
}

export interface ReviewContent {
  item_type?: 'question' | 'chapter' | string
  source?: 'question_bank' | 'free_ai' | 'self_recall'
  criterion?: 'exact_answer_key_v1' | 'self_rating'
  review_token?: string
  pending_answers?: Record<number, string>
  pending_attempt_id?: string
  pending_rating?: number
  concept_lineage?: ConceptLineage | null
  lineage_step?: { prompt: string; current_concept: string } | null
  variant_question?: VariantReviewQuestion | null
  summary: string[]
  questions: VariantReviewQuestion[]
}

export type ReviewResult = {
  feedback: string
  assessment_source: ReviewContent['source'] | 'chapter_review_ai'
  items?: Array<VariantReviewQuestion & { user_answer: string; correct: boolean | null }>
  progress_before?: ReviewTaskItem['progress_before']
  progress_after?: ReviewTaskItem['progress_after']
} & (
  | { schedule_updated: true; score: number; quality: number; next_review_date: string }
  | { schedule_updated: false; score: null; quality: null; next_review_date: null; expected_due_at: string | null }
)

export async function getReviewContent(taskId: number): Promise<ReviewContent> {
  const rating = pendingReviewAttempt(`/api/review/tasks/${taskId}/complete`)
  if (rating?.view === 'chapter_rating' && !rating.done && typeof rating.body.quality === 'number') {
    return { summary: [tr('上次自评的结果尚未确认，请重试。')], questions: [], pending_rating: rating.body.quality }
  }
  const pending = pendingReviewAttempt(`/api/review/${taskId}/submit`)
  if (pending && !pending.done && Array.isArray(pending.body.answers)) {
    const summary = [tr('上次提交的结果尚未确认，已恢复原题目和答案，请重试提交。')]
    if (pending.body.review_token && pending.view) {
      const answers = pending.body.answers as Array<{ question_id: number; answer: string }>
      return { ...pending.view as ReviewContent, review_token: String(pending.body.review_token),
        summary,
        pending_answers: Object.fromEntries(answers.map(a => [a.question_id, a.answer])),
        pending_attempt_id: pending.id }
    }
    // One receipt-only retry for a pre-snapshot submission.
    const answers = pending.body.answers as Array<{ question: string; answer: string }>
    return { summary, pending_attempt_id: pending.id,
      questions: answers.map((a, id) => ({ id, type: 'short_answer', question: a.question })),
      pending_answers: Object.fromEntries(answers.map((a, id) => [id, a.answer])) }
  }
  return apiFetch<ReviewContent>(`/api/review/${taskId}/content`)
}

export async function submitReviewAnswers(
  taskId: number,
  data: { review_token?: string; answers: Array<{ question_id: number; answer: string }>; coach_action_attempt_id?: string | null },
  content: ReviewContent,
): Promise<ReviewResult> {
  const path = `/api/review/${taskId}/submit`
  if (content.pending_answers) {
    const previous = pendingReviewAttempt(path)
    if (!previous || previous.id !== content.pending_attempt_id || previous.body.review_token !== content.review_token) {
      throw new Error(tr('复习记录已变更，请重新打开复习。'))
    }
    return submitReviewAttempt<ReviewResult>(path, previous.body)
  }
  return submitReviewAttempt<ReviewResult>(path, data, {
    questions: content.questions, source: content.source, criterion: content.criterion,
  })
}


/**
 * Summary of due review items across three categories.
 * Contract: GET /api/review/summary
 */
export interface ReviewSummary {
  cards_due: number
  wrong_due: number
  tasks_due: number
  total_due?: number
  items: Array<{
    kind: 'card' | 'wrong' | 'task'
    id: number
    title: string
    due_at: string | null
  }>
}

/** Fetch the due review summary from the backend. */
export async function getReviewSummary(): Promise<ReviewSummary> {
  return await apiFetch<ReviewSummary>('/api/review/summary')
}
