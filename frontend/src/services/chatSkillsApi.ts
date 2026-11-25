import { apiFetch } from './apiClient'

export interface ChatSkillItem {
  id: string
  command: string
  slug: string
  name: string
  description: string
  instructions: string
  enabled: boolean
  revision: number
  source: 'builtin' | 'custom'
}
export interface SkillCatalog { items: ChatSkillItem[]; max_custom: number }
export interface SkillInput {
  slug: string
  name: string
  description: string
  instructions: string
  enabled: boolean
}
export interface SkillPatch {
  expected_revision: number
  slug?: string
  name?: string
  description?: string
  instructions?: string
  enabled?: boolean
}
export const getChatSkills = (): Promise<SkillCatalog> =>
  apiFetch<SkillCatalog>('/api/chat-skills')
export const createChatSkill = (body: SkillInput): Promise<ChatSkillItem> =>
  apiFetch<ChatSkillItem>('/api/chat-skills', { method: 'POST', body: JSON.stringify(body) })
export const updateChatSkill = (id: number, body: SkillPatch): Promise<ChatSkillItem> =>
  apiFetch<ChatSkillItem>('/api/chat-skills/' + id, { method: 'PATCH', body: JSON.stringify(body) })
export const deleteChatSkill = (id: number, expectedRevision: number): Promise<{ deleted: boolean }> =>
  apiFetch<{ deleted: boolean }>('/api/chat-skills/' + id + '?expected_revision=' + expectedRevision, { method: 'DELETE' })
