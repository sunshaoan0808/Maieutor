import { apiFetch } from './apiClient'

export interface StuckHint {
  title: string
  why: string
  starter: string
}

export interface StuckHintsResponse {
  chapter_id: number
  hints: StuckHint[]
}

export function fetchStuckHints(chapterId: number, situation?: string): Promise<StuckHintsResponse> {
  return apiFetch<StuckHintsResponse>('/api/coach/stuck-hints', {
    method: 'POST',
    body: JSON.stringify({ chapter_id: chapterId, ...(situation ? { situation } : {}) }),
  })
}
