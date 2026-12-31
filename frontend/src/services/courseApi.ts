import { apiFetch } from './apiClient'

export interface CourseProgress {
  done: number
  total: number
  percent: number
}

export interface CourseChapterRef {
  id: number
  title: string
  page_start?: number | null
}

export interface CourseNextChapterRef extends CourseChapterRef {
  est_minutes: number
}

export interface CourseItem {
  goal_id: number
  title: string
  material_id?: number | null
  material_title?: string | null
  status: string
  progress: CourseProgress
  current_chapter?: CourseChapterRef | null
  next_chapter?: CourseNextChapterRef | null
  today_task_count: number
  deadline?: string | null
}

export interface CoursesResponse {
  courses: CourseItem[]
  primary_goal_id?: number | null
}

export type NextActionKind = 'lesson' | 'task' | 'review' | 'done' | 'create_course'

export interface NextAction {
  kind: NextActionKind
  title: string
  subtitle: string
  target: string
  reason: string
}

export async function getCourses(): Promise<CoursesResponse> {
  return await apiFetch<CoursesResponse>('/api/courses')
}

export async function getNextAction(): Promise<NextAction> {
  return await apiFetch<NextAction>('/api/next-action')
}

export interface CourseOutcome {
  text: string
  lesson_ids: number[]
}

export interface CourseHealthIssue {
  code: string
  severity: 'block' | 'warn'
  count: number
  message: string
}

export interface CourseHealthMetrics {
  top_level_lessons: number
  all_chapter_rows: number
  content_chars: number
  min_chars: number
  median_chars: number
  max_chars: number
  oversized: number
  empty: number
  misparented: number
  mixed: number
  pack_ready: number
  pack_coverage: number
}

export interface CourseHealth {
  goal_id: number
  material_id: number
  status: 'ok' | 'warn' | 'block'
  repairable: boolean
  issues: CourseHealthIssue[]
  metrics: CourseHealthMetrics
  has_outcomes: boolean
  outcomes: CourseOutcome[]
}

export interface CurriculumRepairResult {
  goal_id: number
  changed: boolean
  reason?: string | null
  before?: Record<string, unknown>
  after?: Record<string, unknown>
  lessons?: {
    count: number
    reused_rows: number
    created_rows: number
    min_chars: number
    max_chars: number
    short_source_lessons: Array<{ title: string; chars: number }>
  }
  used_fallback?: boolean
  outcomes_cleared?: boolean
}

export async function getCourseHealth(goalId: number): Promise<CourseHealth> {
  return await apiFetch<CourseHealth>(`/api/courses/${goalId}/health`)
}

export async function repairCourseCurriculum(goalId: number): Promise<CurriculumRepairResult> {
  return await apiFetch<CurriculumRepairResult>(`/api/courses/${goalId}/curriculum/repair`, {
    method: 'POST',
  })
}

export async function generateCourseOutcomes(goalId: number): Promise<{ goal_id: number; outcomes: CourseOutcome[] }> {
  return await apiFetch(`/api/courses/${goalId}/outcomes/generate`, { method: 'POST' })
}
