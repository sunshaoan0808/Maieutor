import { apiFetch } from './apiClient'

export type RegistrationMode = 'open' | 'invite' | 'closed'

export interface AdminUser {
  id: number
  username: string
  email: string
  is_admin: boolean
  is_active: boolean
  created_at: string | null
  last_login_at: string | null
}
export interface Invite {
  id: number
  note: string
  code_hint: string
  max_uses: number
  used_count: number
  expires_at: string
  revoked_at: string | null
  created_at: string | null
  status: 'active' | 'used_up' | 'expired' | 'revoked'
}
export interface AdminEvent {
  id: number
  action: string
  actor_username: string | null
  target_username: string | null
  detail: Record<string, unknown>
  created_at: string | null
}
export const adminApi = {
  settings: () => apiFetch<{
    registration_mode: RegistrationMode
    registration_mode_source: 'env' | 'admin'
    email_enabled: boolean
    smtp_host: string
    public_base_url_set: boolean
  }>('/api/admin/settings'),
  saveSettings: (registration_mode: RegistrationMode) => apiFetch<{ registration_mode: RegistrationMode }>('/api/admin/settings', {
    method: 'PUT', body: JSON.stringify({ registration_mode }),
  }),
  users: (query = '') => apiFetch<{ items: AdminUser[]; total: number }>(`/api/admin/users?query=${encodeURIComponent(query)}`),
  createUser: (username: string, email: string) => apiFetch<{ user: AdminUser; token: string; expires_at: string }>('/api/admin/users', {
    method: 'POST', body: JSON.stringify({ username, email }),
  }),
  changeUser: (id: number, body: { is_active?: boolean; is_admin?: boolean }) => apiFetch<AdminUser>(`/api/admin/users/${id}`, {
    method: 'PATCH', body: JSON.stringify(body),
  }),
  deleteUser: (id: number, adminPassword: string) => apiFetch<{ deletion_id: string; status: string }>(
    '/api/admin/users/' + id, {
      method: 'DELETE', body: JSON.stringify({ password: adminPassword }),
    }),
  resetLink: (id: number) => apiFetch<{ token: string; expires_at: string }>(`/api/admin/users/${id}/reset-link`, { method: 'POST' }),
  invites: () => apiFetch<Invite[]>('/api/admin/invites'),
  createInvite: (body: { note: string; max_uses: number; expires_in_days: number }) => apiFetch<{ invite: Invite; code: string }>('/api/admin/invites', {
    method: 'POST', body: JSON.stringify(body),
  }),
  revokeInvite: (id: number) => apiFetch<Invite>(`/api/admin/invites/${id}`, { method: 'DELETE' }),
  emailTest: () => apiFetch<{ ok: boolean; email: string }>('/api/admin/email/test', { method: 'POST' }),
  events: () => apiFetch<AdminEvent[]>('/api/admin/events?limit=20'),
}
