import { apiFetch } from './apiClient'

export interface OAuthScope {
  scope: string
  description: string
}

export interface OAuthClientInfo {
  id: string
  name: string
  host: string | null
}

export interface ConsentRequest {
  client: OAuthClientInfo
  redirect_host: string | null
  scopes: OAuthScope[]
  account: { id: number; username: string }
  expires_at: string
  lifetime_days_options: number[]
  default_lifetime_days: number
}

export interface ConnectedApp {
  id: number
  client: OAuthClientInfo
  scopes: OAuthScope[]
  lifetime_days: number
  created_at: string
  last_used_at: string
  expires_at: string | null
}

const requestPath = (requestId: string) => `/api/oauth/requests/${encodeURIComponent(requestId)}`

export function getConsentRequest(requestId: string): Promise<ConsentRequest> {
  return apiFetch<ConsentRequest>(requestPath(requestId))
}

export function decideConsent(requestId: string, approve: boolean, lifetimeDays: number): Promise<{ redirect_to: string }> {
  return apiFetch<{ redirect_to: string }>(`${requestPath(requestId)}/decision`, {
    method: 'POST',
    body: JSON.stringify({ approve, lifetime_days: lifetimeDays }),
  })
}

export function listConnectedApps(): Promise<{ grants: ConnectedApp[]; lifetime_days_options: number[] }> {
  return apiFetch('/api/oauth/grants')
}

export function setConnectionLifetime(grantId: number, lifetimeDays: number): Promise<ConnectedApp> {
  return apiFetch<ConnectedApp>(`/api/oauth/grants/${grantId}`, {
    method: 'PATCH',
    body: JSON.stringify({ lifetime_days: lifetimeDays }),
  })
}

export function disconnectApp(grantId: number): Promise<{ ok: boolean }> {
  return apiFetch<{ ok: boolean }>(`/api/oauth/grants/${grantId}`, { method: 'DELETE' })
}

/** Hand the browser back to the connecting app. */
export function leaveFor(target: string): void {
  window.location.assign(target)
}

/** Only leave Mnemox for an https address (http only for a local client), never e.g. javascript:. */
export function safeRedirectTarget(value: string): string | null {
  try {
    const url = new URL(value)
    const local =
      url.hostname === 'localhost' ||
      url.hostname === '127.0.0.1' ||
      url.hostname === '[::1]' ||
      url.hostname === '::1'
    return url.protocol === 'https:' || (url.protocol === 'http:' && local) ? url.toString() : null
  } catch {
    return null
  }
}
