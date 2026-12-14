import { apiFetch } from './apiClient'

/* ---------------------------------------------------------------------------
   Reader state — where the reader stopped, the bookmarks they dropped and the
   annotations they wrote. Offsets are character offsets into the material's
   canonical text; percent is 0–100 of the scroll height, so a client can show
   「约 42%」 without the text at hand.
   ------------------------------------------------------------------------- */

export interface MaterialProgress {
  material_id: number
  offset: number
  percent: number
  chapter_title?: string | null
  /** 停驻处原文片段；正文换版本后靠它重新定位。 */
  quote?: string | null
  quote_prefix?: string | null
  quote_suffix?: string | null
  content_hash?: string | null
  device_id?: string | null
  /** 最近写入的阅读模式：text=字符偏移，pdf=offset 存页码，epub=offset 存章节序号。 */
  mode?: 'text' | 'pdf' | 'epub' | null
  /** 章节内/页内更精确的位置（JSON），配合 mode 使用。 */
  locator?: string | null
  updated_at: string
}

export interface SaveProgressInput {
  offset: number
  percent: number
  chapter_title?: string | null
  quote?: string | null
  quote_prefix?: string | null
  quote_suffix?: string | null
  content_hash?: string | null
  device_id?: string | null
  mode?: 'text' | 'pdf' | 'epub' | null
  locator?: string | null
}

export interface MaterialBookmark {
  id: number
  offset: number
  percent: number
  label?: string | null
  chapter_title?: string | null
  quote?: string | null
  quote_prefix?: string | null
  quote_suffix?: string | null
  content_hash?: string | null
  /** 跨视图定位：EPUB 用 CFI/spine，PDF 用页码与归一化矩形（JSON 字符串）。 */
  locator?: string | null
  created_at: string
}

export interface BookmarkListResponse {
  items: MaterialBookmark[]
}

export interface CreateBookmarkInput {
  offset: number
  percent: number
  label?: string | null
  chapter_title?: string | null
  quote?: string | null
  quote_prefix?: string | null
  quote_suffix?: string | null
  content_hash?: string | null
  locator?: string | null
}

export interface MaterialAnnotation {
  id: number
  quote: string
  start_offset: number
  end_offset: number
  body: string
  color: string
  chapter_title?: string | null
  quote_prefix?: string | null
  quote_suffix?: string | null
  content_hash?: string | null
  locator?: string | null
  created_at: string
  updated_at: string
}

export interface AnnotationListResponse {
  items: MaterialAnnotation[]
}

export interface CreateAnnotationInput {
  quote: string
  start_offset: number
  end_offset: number
  body: string
  color?: string
  chapter_title?: string | null
  quote_prefix?: string | null
  quote_suffix?: string | null
  content_hash?: string | null
  locator?: string | null
}

export interface UpdateAnnotationInput {
  body?: string
  color?: string
}

export async function getReadingProgress(materialId: number): Promise<MaterialProgress> {
  return await apiFetch<MaterialProgress>(`/api/materials/${materialId}/progress`)
}

export async function saveReadingProgress(
  materialId: number,
  input: SaveProgressInput,
): Promise<MaterialProgress> {
  return await apiFetch<MaterialProgress>(`/api/materials/${materialId}/progress`, {
    method: 'PUT',
    body: JSON.stringify(input),
  })
}

export async function listBookmarks(materialId: number): Promise<BookmarkListResponse> {
  return await apiFetch<BookmarkListResponse>(`/api/materials/${materialId}/bookmarks`)
}

export async function createBookmark(
  materialId: number,
  input: CreateBookmarkInput,
): Promise<MaterialBookmark> {
  return await apiFetch<MaterialBookmark>(`/api/materials/${materialId}/bookmarks`, {
    method: 'POST',
    body: JSON.stringify(input),
  })
}

export async function deleteBookmark(bookmarkId: number): Promise<void> {
  await apiFetch<void>(`/api/materials/bookmarks/${bookmarkId}`, { method: 'DELETE' })
}

export async function listAnnotations(materialId: number): Promise<AnnotationListResponse> {
  return await apiFetch<AnnotationListResponse>(`/api/materials/${materialId}/annotations`)
}

export async function createAnnotation(
  materialId: number,
  input: CreateAnnotationInput,
): Promise<MaterialAnnotation> {
  return await apiFetch<MaterialAnnotation>(`/api/materials/${materialId}/annotations`, {
    method: 'POST',
    body: JSON.stringify(input),
  })
}

export async function updateAnnotation(
  annotationId: number,
  input: UpdateAnnotationInput,
): Promise<MaterialAnnotation> {
  return await apiFetch<MaterialAnnotation>(`/api/materials/annotations/${annotationId}`, {
    method: 'PATCH',
    body: JSON.stringify(input),
  })
}

export async function deleteAnnotation(annotationId: number): Promise<void> {
  await apiFetch<void>(`/api/materials/annotations/${annotationId}`, { method: 'DELETE' })
}
