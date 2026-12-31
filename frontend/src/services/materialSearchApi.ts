import { apiFetch } from './apiClient'

export interface MaterialSearchHit {
  index: number
  offset: number
  snippet: string
  page_no: number | null
}

export interface MaterialSearchResponse {
  query: string
  total: number
  items: MaterialSearchHit[]
  truncated: boolean
}

export async function searchMaterialContent(
  materialId: number,
  query: string,
  options: { limit?: number; offset?: number } = {},
): Promise<MaterialSearchResponse> {
  const params = new URLSearchParams({ q: query })
  if (options.limit != null) params.set('limit', String(options.limit))
  if (options.offset != null) params.set('offset', String(options.offset))
  return apiFetch<MaterialSearchResponse>(
    `/api/materials/${materialId}/search?${params.toString()}`,
  )
}
