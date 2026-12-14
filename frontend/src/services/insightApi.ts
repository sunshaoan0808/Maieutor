import { apiFetch } from './apiClient'

/** 一条问答洞见：问题、结论、出处页码（对标 open-notebook SourceInsight）。 */
export interface MaterialInsight {
  id: number
  material_id: number
  chapter_id: number | null
  kind: string
  question: string | null
  answer: string
  pages: number[]
  conversation_id: number | null
  created_at: string | null
}

export interface InsightListResponse {
  items: MaterialInsight[]
  total: number
}

/** 归一化正文包围盒 `[x, y, w, h]`（0..1），按页码字符串索引。 */
export type PageCropBox = [number, number, number, number]

export interface PageCropsResponse {
  enabled: boolean
  pages: Record<string, PageCropBox>
  page_count?: number | null
}

export async function listInsights(materialId: number, limit = 50): Promise<InsightListResponse> {
  return apiFetch<InsightListResponse>(`/api/materials/${materialId}/insights?limit=${limit}`)
}

export async function createInsight(
  materialId: number,
  body: { answer: string; question?: string | null; chapter_id?: number | null },
): Promise<MaterialInsight> {
  return apiFetch<MaterialInsight>(`/api/materials/${materialId}/insights`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export async function deleteInsight(insightId: number): Promise<void> {
  await apiFetch<void>(`/api/materials/insights/${insightId}`, { method: 'DELETE' })
}

/** PDF 每页裁边框（首次请求服务端算一次并落库）。 */
export async function getPageCrops(materialId: number): Promise<PageCropsResponse> {
  return apiFetch<PageCropsResponse>(`/api/materials/${materialId}/page-crops`)
}

/** 金句卡是 `<img>` / `<a download>` 直接取，靠会话 cookie 鉴权。 */
export function quoteCardUrl(highlightId: number, theme = 'amber'): string {
  return `/api/materials/highlights/${highlightId}/card.png?theme=${encodeURIComponent(theme)}`
}
