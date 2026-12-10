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
