import { apiFetch } from './apiClient'
import type { ApiSessionScope } from './sessionScope'

export type PersonalTokenScope = 'mnemox.read' | 'mnemox.sync' | 'mnemox.write'

export interface PersonalToken {
  id: number
  name: string
  token_hint: string
  scopes: PersonalTokenScope[]
  created_at: string
  expires_at: string | null
  last_used_at: string | null
  revoked_at: string | null
  status: 'active' | 'expired' | 'revoked'
}

export function listPersonalTokens(session?: ApiSessionScope): Promise<{ tokens: PersonalToken[] }> {
  return apiFetch('/api/oauth/personal-tokens', {}, session)
}

export function createPersonalToken(
  name: string, scopes: PersonalTokenScope[], lifetimeDays: 0 | 30 | 90,
  session?: ApiSessionScope,
): Promise<PersonalToken & { token: string }> {
  return apiFetch('/api/oauth/personal-tokens', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name, scopes, lifetime_days: lifetimeDays }),
  }, session)
}

export function revokePersonalToken(id: number, session?: ApiSessionScope): Promise<{ ok: boolean }> {
  return apiFetch(`/api/oauth/personal-tokens/${id}`, { method: 'DELETE' }, session)
}
