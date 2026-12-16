import { apiFetch } from './apiClient'

export type CompanionSlot = 'npc_a' | 'npc_b' | 'npc_c'

export interface WorldCompanion {
  slot: CompanionSlot
  name: string
  bio: string
  pronoun: string
  personality: string
  /** 自定义头像地址（限当前用户上传目录）；旧数据/未设置时为空或缺省 */
  avatar_url?: string
}

export interface World {
  id: number
  name: string
  story: string
  learner_profile: string
  is_active: boolean
  companions: WorldCompanion[]
}

export interface WorldsResponse {
  worlds: World[]
  active_world_id: number | null
}

export interface WorldPatch {
  name?: string
  story?: string
  learner_profile?: string
}

export interface CompanionPatch {
  name?: string
  bio?: string
  pronoun?: string
  personality?: string
  avatar_url?: string
}

export interface NuwaReply {
  reply: string
  changed: string[]
  world: World
}

const WORLDS_PATH = '/api/worlds'

export function listWorlds(): Promise<WorldsResponse> {
  return apiFetch<WorldsResponse>(WORLDS_PATH)
}

export function createWorld(name: string): Promise<World> {
  return apiFetch<World>(WORLDS_PATH, {
    method: 'POST',
    body: JSON.stringify({ name }),
  })
}

export function updateWorld(id: number, patch: WorldPatch): Promise<World> {
  return apiFetch<World>(`${WORLDS_PATH}/${id}`, {
    method: 'PATCH',
    body: JSON.stringify(patch),
  })
}

export function updateCompanion(
  id: number,
  slot: CompanionSlot,
  patch: CompanionPatch,
): Promise<WorldCompanion> {
  return apiFetch<WorldCompanion>(`${WORLDS_PATH}/${id}/companions/${slot}`, {
    method: 'PATCH',
    body: JSON.stringify(patch),
  })
}

export function activateWorld(id: number): Promise<World> {
  return apiFetch<World>(`${WORLDS_PATH}/${id}/activate`, {
    method: 'POST',
  })
}

export function talkToNuwa(id: number, message: string): Promise<NuwaReply> {
  return apiFetch<NuwaReply>(`${WORLDS_PATH}/${id}/nuwa`, {
    method: 'POST',
    body: JSON.stringify({ message }),
  })
}
