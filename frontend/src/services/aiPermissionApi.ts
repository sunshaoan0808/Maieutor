import { apiFetch } from './apiClient'

const API_BASE = '/api/ai'

export type AiPermissionMode = 'readonly' | 'confirm' | 'manage'

export interface AiPermission {
  mode: AiPermissionMode
  updated_at: string
}

export interface AiAction {
  id: number
  tool: string
  summary: string
  created_at: string
  conversation_id?: number | null
  turn_id?: string | number | null
}

export interface AiActionApproval {
  status: 'approved' | 'failed'
  result?: unknown
  error?: string
}

export interface AiActionRejection {
  status: 'rejected'
}

export function getAiPermission(): Promise<AiPermission> {
  return apiFetch<AiPermission>(`${API_BASE}/permissions`)
}

export function setAiPermission(mode: AiPermissionMode): Promise<AiPermission> {
  return apiFetch<AiPermission>(`${API_BASE}/permissions`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ mode }),
  })
}

export function listPendingAiActions(limit = 20): Promise<AiAction[]> {
  return apiFetch<AiAction[]>(`${API_BASE}/actions?status=pending&limit=${encodeURIComponent(limit)}`)
}

export function listPendingAiActionsForConversation(
  conversationId: number,
  limit = 20,
): Promise<AiAction[]> {
  const params = new URLSearchParams({
    status: 'pending',
    conversation_id: String(conversationId),
    limit: String(limit),
  })
  return apiFetch<AiAction[]>(`${API_BASE}/actions?${params.toString()}`)
}

export function approveAiAction(id: number): Promise<AiActionApproval> {
  return apiFetch<AiActionApproval>(`${API_BASE}/actions/${encodeURIComponent(id)}/approve`, {
    method: 'POST',
  })
}

export function rejectAiAction(id: number): Promise<AiActionRejection> {
  return apiFetch<AiActionRejection>(`${API_BASE}/actions/${encodeURIComponent(id)}/reject`, {
    method: 'POST',
  })
}
