import { apiFetch } from './apiClient'
import { World } from './worldsApi'

export interface AgoraListing {
  id: number
  name: string
  story: string
  learner_profile: string
  companions: {
    slot: 'npc_a' | 'npc_b' | 'npc_c'
    name: string
    bio: string
    pronoun: string
    personality: string
  }[]
  is_mine: boolean
}

export interface AgoraListResponse {
  listings: AgoraListing[]
  total: number
}

const AGORA_PATH = '/api/agora'

export function listAgora(q?: string): Promise<AgoraListResponse> {
  const url = q ? `${AGORA_PATH}?q=${encodeURIComponent(q)}` : AGORA_PATH
  return apiFetch<AgoraListResponse>(url)
}

export function publishWorld(worldId: number): Promise<AgoraListing> {
  return apiFetch<AgoraListing>(`${AGORA_PATH}/publish`, {
    method: 'POST',
    body: JSON.stringify({ world_id: worldId }),
  })
}

export function deleteListing(id: number): Promise<void> {
  return apiFetch<void>(`${AGORA_PATH}/${id}`, {
    method: 'DELETE',
  })
}

export function copyListing(id: number): Promise<World> {
  return apiFetch<World>(`${AGORA_PATH}/${id}/copy`, {
    method: 'POST',
  })
}
