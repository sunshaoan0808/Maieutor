import { apiFetch } from './apiClient'
import type { HighlightListResponse } from './highlightApi'
import type { AnnotationListResponse, BookmarkListResponse } from './readerStateApi'
import type { LessonWrapup } from './wrapupApi'

export interface LessonTerm {
  term: string
  definition: string
  page?: number | null
}

export interface LessonQuickCheck {
  question: string
  answer: string
}

export interface LessonPack {
  objective: string
  key_points: string[]
  terms: LessonTerm[]
  summary: string
  brief?: string | null
  generated_at: string
  provider_model?: string | null
  mental_model?: string | null
  quick_checks?: LessonQuickCheck[]
}

export interface LessonChapterRef {
  id: number
  title: string
}

export interface LessonChapter {
  id: number
  /** 本章所属材料；高亮 / 批注 / 书签都按材料落库。 */
  material_id?: number | null
  title: string
  /** 本章正文在材料全文里的起始字符偏移（后端解析出来的定位锚点）。 */
  source_start?: number | null
  material_length?: number | null
  order_index?: number | null
  content: string
  page_count?: number | null
  page_start?: number | null
  page_end?: number | null
}

export interface LessonNeighbors {
  prev?: LessonChapterRef | null
  next?: LessonChapterRef | null
}

export interface LessonProgress {
  done: number
  total: number
  percent: number
  goal_title: string
  /** 当前课时在本书里的序号（1 起）。标题栏「第 N/M 章」用它，不用 done。 */
  position: number
}

export interface LessonFigure {
  label: string
  page: number
  caption: string
  url: string
}

export interface LessonDetail {
  chapter: LessonChapter
  lesson?: LessonPack | null
  neighbors: LessonNeighbors
  progress: LessonProgress
  latest_attempt_id?: number | null
  practice_task_id?: number | null
  figures?: LessonFigure[]
  existing_cards?: number
}

export interface LessonGenerateResult {
  lesson: LessonPack
  cached: boolean
}

export interface LessonCompleteResult {
  next_chapter?: LessonChapterRef | null
  progress: LessonProgress
  completed_task_ids: number[]
}

/** 课时页首屏一次拿齐：课文详情 + 结课回顾 + 该材料全部标记。 */
export interface LessonBundleResponse {
  lesson: LessonDetail
  wrapup: LessonWrapup | null
  highlights: HighlightListResponse
  annotations: AnnotationListResponse
  bookmarks: BookmarkListResponse
}

export async function getLesson(chapterId: number, goalId?: number): Promise<LessonDetail> {
  return await apiFetch<LessonDetail>(`/api/lessons/chapters/${chapterId}${goalId ? `?goal_id=${goalId}` : ''}`)
}

export async function getLessonBundle(chapterId: number, goalId?: number): Promise<LessonBundleResponse> {
  return await apiFetch<LessonBundleResponse>(`/api/lessons/chapters/${chapterId}/bundle${goalId ? `?goal_id=${goalId}` : ''}`)
}

export async function generateLesson(chapterId: number, force = false): Promise<LessonGenerateResult> {
  return await apiFetch<LessonGenerateResult>(
    `/api/lessons/chapters/${chapterId}/generate${force ? '?force=true' : ''}`,
    { method: 'POST' },
  )
}

export async function completeLesson(chapterId: number, goalId?: number): Promise<LessonCompleteResult> {
  return await apiFetch<LessonCompleteResult>(
    `/api/lessons/chapters/${chapterId}/complete${goalId ? `?goal_id=${goalId}` : ''}`,
    { method: 'POST' },
  )
}

/** Result of generating memory cards from a completed chapter. */
export interface ChapterCardsResult {
  created: number
  cards: Array<{ id: number; front: string; back: string }>
  /** 本章还能出几张（去掉已存在的正面之后） */
  available?: number
  /** 因正面重复被跳过的候选数 */
  skipped?: number
}

/**
 * Generate Anki cards from a completed chapter.
 * Contract: POST /api/lessons/chapters/{chapterId}/cards?count=N
 * count 1..5，默认 3。制卡纯本地拼装、不调模型，没有算力成本。
 */
export async function generateChapterCards(
  chapterId: number,
  count = 3,
): Promise<ChapterCardsResult> {
  const qs = count === 3 ? '' : `?count=${count}`
  return await apiFetch<ChapterCardsResult>(
    `/api/lessons/chapters/${chapterId}/cards${qs}`,
    { method: 'POST' },
  )
}
