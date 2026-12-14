import { apiFetch } from './apiClient'

export interface MaterialHighlight {
  id: number
  quote: string
  start_offset: number
  end_offset: number
  color: string
  note?: string | null
  chapter_id?: number | null
  /** 跨视图定位：EPUB 用 CFI/spine，PDF 用页码与归一化矩形（JSON 字符串）。 */
  locator?: string | null
  created_at: string
}

export interface HighlightListResponse {
  items: MaterialHighlight[]
}

export interface CreateHighlightInput {
  quote: string
  start_offset: number
  end_offset: number
  color?: string
  note?: string | null
  chapter_id?: number | null
  locator?: string | null
}

export interface UpdateHighlightInput {
  color?: string
  note?: string | null
}

export async function listHighlights(materialId: number): Promise<HighlightListResponse> {
  return await apiFetch<HighlightListResponse>(`/api/materials/${materialId}/highlights`)
}

export async function createHighlight(
  materialId: number,
  input: CreateHighlightInput,
): Promise<MaterialHighlight> {
  return await apiFetch<MaterialHighlight>(`/api/materials/${materialId}/highlights`, {
    method: 'POST',
    body: JSON.stringify(input),
  })
}

export async function updateHighlight(
  highlightId: number,
  input: UpdateHighlightInput,
): Promise<MaterialHighlight> {
  return await apiFetch<MaterialHighlight>(`/api/materials/highlights/${highlightId}`, {
    method: 'PATCH',
    body: JSON.stringify(input),
  })
}

export async function deleteHighlight(highlightId: number): Promise<void> {
  await apiFetch<void>(`/api/materials/highlights/${highlightId}`, { method: 'DELETE' })
}
