import { apiFetch } from './apiClient'

export interface UserInfo {
  id: number
  username: string
  email: string
  is_active: boolean
  created_at: string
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
): Promise<UserInfo> {
  const res = await fetch('/api/auth/register', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, email, password }),
    credentials: 'same-origin',
  })

  if (!res.ok) {
    const err = await res.json().catch(() => null)
    throw new Error(extractErrorMessage(err, '注册失败'))
  }

  return res.json()
}

export async function getMe(): Promise<UserInfo | null> {
  for (let attempt = 0; attempt < 3; attempt++) {
    try {
      return await apiFetch<UserInfo>('/api/auth/me')
    } catch (error) {
      // Rate limiting is not an authentication failure; retry with backoff.
      if ((error as { status?: number })?.status === 429) {
        if (attempt === 2) throw error
        await new Promise(resolve => setTimeout(resolve, 1000 * 2 ** attempt))
        continue
      }
      return null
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
