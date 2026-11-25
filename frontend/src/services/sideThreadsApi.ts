import { apiFetch } from './apiClient'

export interface SideThreadMessage {
  role: 'user' | 'assistant'
  content: string
  created_at?: string
  model?: string
}

export interface SideThreadItem {
  id: number
  conversation_id: number | null
  material_id: number | null
  term: string
  source_excerpt: string | null
  messages: SideThreadMessage[]
  confusion_point: string | null
  resolution_summary: string | null
  review_prompt: string | null
  review_answer: string | null
  distill_model: string | null
  status: 'open' | 'resolved' | 'needs_review' | 'dismissed'
  inject_main_context: boolean
  anki_card_id: number | null
  anki_dismissed: boolean
  created_at: string
  updated_at: string
}

export interface SideThreadToAnkiResult {
  created: boolean
  card: {
    id: number
    front: string
    back: string
    tags: string | null
    note: string | null
  }
  thread: SideThreadItem
}

export async function listSideThreads(params?: {
  conversationId?: number | null
  pendingAnki?: boolean
  status?: string
  limit?: number
}): Promise<SideThreadItem[]> {
  const query = new URLSearchParams()
  if (params?.conversationId) query.set('conversation_id', String(params.conversationId))
  if (params?.pendingAnki) query.set('pending_anki', 'true')
  if (params?.status) query.set('status', params.status)
  if (params?.limit) query.set('limit', String(params.limit))
  const suffix = query.toString() ? `?${query.toString()}` : ''
  const res = await apiFetch<{ items: SideThreadItem[] }>(`/api/side-threads${suffix}`)
  return res.items
}

export function createSideThread(body: {
  term: string
  source_excerpt?: string
  conversation_id?: number | null
  material_id?: number | null
  inject_main_context?: boolean
}): Promise<SideThreadItem> {
  return apiFetch<SideThreadItem>('/api/side-threads', {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export function askSideThread(
  threadId: number,
  body: { question: string; prefer_fast?: boolean },
): Promise<SideThreadItem> {
  return apiFetch<SideThreadItem>(`/api/side-threads/${threadId}/messages`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export function settleSideThread(
  threadId: number,
  body: { status: 'resolved' | 'needs_review'; inject_main_context?: boolean },
): Promise<SideThreadItem> {
  return apiFetch<SideThreadItem>(`/api/side-threads/${threadId}/settle`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export function patchSideThread(
  threadId: number,
  body: {
    inject_main_context?: boolean
    status?: 'open' | 'resolved' | 'needs_review' | 'dismissed'
    anki_dismissed?: boolean
  },
): Promise<SideThreadItem> {
  return apiFetch<SideThreadItem>(`/api/side-threads/${threadId}`, {
    method: 'PATCH',
    body: JSON.stringify(body),
  })
}

export function convertSideThreadToAnki(
  threadId: number,
  body?: { front?: string; back?: string; tags?: string },
): Promise<SideThreadToAnkiResult> {
  return apiFetch<SideThreadToAnkiResult>(`/api/side-threads/${threadId}/to-anki`, {
    method: 'POST',
    body: JSON.stringify(body ?? {}),
  })
}

export async function deleteSideThread(threadId: number): Promise<void> {
  await apiFetch(`/api/side-threads/${threadId}`, { method: 'DELETE' })
}
