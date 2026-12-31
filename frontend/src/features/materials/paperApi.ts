import { apiFetch } from '../../services/apiClient'

export interface PaperCandidate {
  paper_id: string
  title: string
  authors: string[]
  year: number | null
  venue: string | null
  doi: string | null
  abstract: string | null
  cited_by_count: number
  is_oa: boolean
  pdf_url: string | null
  landing_url: string | null
  source: 'openalex' | 'arxiv' | string
}

export interface PaperSearchResponse {
  items: PaperCandidate[]
}

export interface PaperImportResponse {
  id: number
  title: string
  duplicate: boolean
}

export function searchPapers(query: string, limit = 10): Promise<PaperSearchResponse> {
  const params = new URLSearchParams({ q: query, limit: String(limit) })
  return apiFetch<PaperSearchResponse>(`/api/papers/search?${params.toString()}`)
}

export function importPaper(body: {
  title: string
  pdf_url: string
  sync_to_rag?: boolean
}): Promise<PaperImportResponse> {
  return apiFetch<PaperImportResponse>('/api/papers/import', {
    method: 'POST',
    body: JSON.stringify({ sync_to_rag: true, ...body }),
  })
}
