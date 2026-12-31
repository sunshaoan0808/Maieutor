import { apiFetch } from './apiClient'

export interface AiBudgetState {
  period: string
  enabled: boolean
  monthly_token_limit: number
  used_tokens: number
  remaining_tokens: number
  usage_percent: number
  calls: number
  cost_usd: number
  exceeded: boolean
  overage_consent: boolean
  blocked: boolean
}

export const getAiBudget = () => apiFetch<AiBudgetState>('/api/ai-budget')

export const saveAiBudget = (body: { monthly_token_limit?: number; enabled?: boolean }) =>
  apiFetch<AiBudgetState>('/api/ai-budget', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })

export const consentAiOverage = () =>
  apiFetch<AiBudgetState>('/api/ai-budget/consent', { method: 'POST' })

export const revokeAiOverage = () =>
  apiFetch<AiBudgetState>('/api/ai-budget/consent', { method: 'DELETE' })

export function formatTokens(value: number): string {
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(value % 1_000_000 === 0 ? 0 : 1)}M`
  if (value >= 1_000) return `${(value / 1_000).toFixed(value % 1_000 === 0 ? 0 : 1)}K`
  return String(value)
}
