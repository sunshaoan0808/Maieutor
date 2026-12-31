import { apiFetch } from './apiClient'

export interface DayProgress {
  day: string
  time_zone: string
  focus_minutes: number
  pomodoros: number
  reviews: { done: number; items: number; remembered: number }
  evaluations: { id: number; task_title: string | null; score: number | null; verdict: string | null }[]
  quizzes: { id: number; chapter_title: string | null; score: number }[]
  mastery_changes: { name: string; before: number; after: number }[]
  /** Concepts with direct evidence today, grouped by chapter; `new` = first time ever. */
  concepts_lit?: { chapter_id: number; chapter_title: string; concepts: { id: number; name: string; new: boolean }[] }[]
  tasks_done: number
  tasks_total: number
  has_activity: boolean
  due_reviews: number
  tomorrow_reviews: number
  goal_changes: { goal_id: number; name: string; before: number; after: number }[]
  streak: number
  tomorrow_task: { id: number; title: string } | null
  completion_ready: boolean
}
export const dayProgressKey = ['day-progress'] as const
export const TASK_COMPLETED_EVENT = 'learning:task-completed'

/** Call only after a successful server completion, never on render or cached GET. */
export function notifyTaskCompleted(): void {
  window.dispatchEvent(new Event(TASK_COMPLETED_EVENT))
}
export function getDayProgress(day: 'today' | 'yesterday' = 'today'): Promise<DayProgress> {
  return apiFetch('/api/learning/day-progress?day=' + day)
}
export function claimDayCompletion(day: string): Promise<{ claimed: boolean; day: string; progress: DayProgress | null }> {
  return apiFetch('/api/learning/day-completion/claim', { method: 'POST', body: JSON.stringify({ day }) })
}
export function snoozeReviewReminder(day: string): Promise<{ scheduled: boolean; remind_at: string | null; reason: string }> {
  return apiFetch('/api/learning/review-reminder/snooze', { method: 'POST', body: JSON.stringify({ day }) })
}
