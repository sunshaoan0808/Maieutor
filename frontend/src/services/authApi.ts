import { apiFetch } from './apiClient'
import type { Locale } from '../i18n'

export interface UserInfo {
  id: number
  username: string
  email: string
  is_active: boolean
  created_at: string
  locale?: Locale
  is_admin?: boolean
  last_login_at?: string | null
  email_verified?: boolean
  pending_email?: string | null
}

/**
 * Extract a human-readable error message from a FastAPI error response.
 * FastAPI returns `{detail: "string"}` for HTTPException but
 * `{detail: [{msg: "...", loc: [...]}]}` for Pydantic validation errors.
 */
function extractErrorMessage(err: any, fallback: string): string {
  if (!err) return fallback
  const detail = err.detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail) && detail.length > 0) {
    // Pydantic validation error - join all messages
    return detail
      .map((d: any) => {
        const field = Array.isArray(d.loc) ? d.loc[d.loc.length - 1] : ''
        const msg = d.msg || ''
        return field ? `${field}: ${msg}` : msg
      })
      .join('；')
  }
  return fallback
}

export async function login(username: string, password: string): Promise<string> {
  const body = new URLSearchParams()
  body.set('username', username)
  body.set('password', password)

  const res = await fetch('/api/auth/login', {
    method: 'POST',
    body,
    credentials: 'same-origin',
  })

  if (!res.ok) {
    const err = await res.json().catch(() => null)
    throw new Error(extractErrorMessage(err, '登录失败'))
  }

  const data = await res.json()
  return data.access_token
}

export async function register(
  username: string,
  email: string,
  password: string,
  inviteCode?: string,
): Promise<UserInfo> {
  const res = await fetch('/api/auth/register', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, email, password, invite_code: inviteCode || undefined, sign_in: true }),
    credentials: 'same-origin',
  })

  if (!res.ok) {
    const err = await res.json().catch(() => null)
    throw new Error(extractErrorMessage(err, '注册失败'))
  }

  return res.json()
}

export async function updateUserLocale(locale: Locale): Promise<UserInfo> {
  return await apiFetch<UserInfo>('/api/auth/locale', {
    method: 'PUT',
    body: JSON.stringify({ locale }),
  })
}

export function isAuthUnreachableError(error: unknown): boolean {
  if (!error) return false
  if (error instanceof TypeError) return true
  if (error instanceof DOMException && (error.name === 'AbortError' || error.name === 'TimeoutError')) {
    return true
  }
  if (typeof error === 'object') {
    const { status, code, name } = error as { status?: unknown; code?: unknown; name?: unknown }
    if (status === 401 || status === 403) return false
    if (code === 'NETWORK_ERROR') return true
    if (typeof status === 'number' && status >= 500 && status <= 599) return true
    if (name === 'AbortError' || name === 'TimeoutError') return true
  }
  return false
}

export async function getMe(): Promise<UserInfo | null> {
  for (let attempt = 0; attempt < 3; attempt++) {
    try {
      return await apiFetch<UserInfo>('/api/auth/me', { authRedirect: false, quiet: true })
    } catch (error) {
      const status = (error as { status?: number })?.status
      // Rate limiting is not an authentication failure; retry with backoff.
      if (status === 429) {
        if (attempt === 2) throw error
        await new Promise(resolve => setTimeout(resolve, 1000 * 2 ** attempt))
        continue
      }
      if (status === 401 || status === 403) {
        return null
      }
      throw error
    }
  }
  return null
}

export async function logoutSession(expectedUserId?: number, allDevices = false): Promise<void> {
  try {
    await apiFetch(allDevices ? '/api/auth/logout-all' : '/api/auth/logout', {
      method: 'POST',
      headers: expectedUserId === undefined ? undefined : { 'X-Mnemox-User-Id': String(expectedUserId) },
    })
  } catch {
    // The browser may already have an expired cookie; local logout should
    // still complete in that case.
  }
}

export async function changePassword(currentPassword: string, newPassword: string): Promise<void> {
  await apiFetch('/api/auth/password', {
    method: 'POST',
    body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
  })
}

export async function checkPasswordReset(token: string): Promise<{ valid: boolean; username?: string }> {
  const res = await fetch('/api/auth/password-reset/check', {
    method: 'POST',
    credentials: 'omit',
    cache: 'no-store',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ token }),
  })
  if (!res.ok) throw new Error('链接检查失败')
  return res.json()
}

export async function confirmPasswordReset(token: string, password: string): Promise<void> {
  const res = await fetch('/api/auth/password-reset/confirm', {
    method: 'POST',
    credentials: 'omit',
    cache: 'no-store',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ token, new_password: password }),
  })
  if (!res.ok) {
    const err = await res.json().catch(() => null)
    throw new Error(extractErrorMessage(err, '设置新密码失败'))
  }
}

export async function changeEmail(currentPassword: string, newEmail: string): Promise<{ status: 'changed' | 'pending'; user: UserInfo }> {
  return apiFetch('/api/auth/email/change', {
    method: 'POST', body: JSON.stringify({ current_password: currentPassword, new_email: newEmail }),
  })
}

export async function requestPasswordResetEmail(login: string): Promise<void> {
  const res = await fetch('/api/auth/password-reset/request', {
    method: 'POST', credentials: 'omit', cache: 'no-store',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ login }),
  })
  if (!res.ok) {
    const body = await res.json().catch(() => null)
    throw new Error(extractErrorMessage(body, '无法发送重置邮件'))
  }
}

export async function sendVerificationEmail(): Promise<void> {
  await apiFetch('/api/auth/email/verify/send', { method: 'POST' })
}

export async function cancelPendingEmail(): Promise<void> {
  await apiFetch('/api/auth/email/pending', { method: 'DELETE' })
}

export async function confirmVerificationEmail(token: string): Promise<{ status: 'verified' | 'changed' }> {
  const res = await fetch('/api/auth/email/verify/confirm', {
    method: 'POST', credentials: 'omit', cache: 'no-store',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ token }),
  })
  if (!res.ok) {
    const body = await res.json().catch(() => null)
    throw new Error(extractErrorMessage(body, '链接无效或已过期'))
  }
  return await res.json()
}
