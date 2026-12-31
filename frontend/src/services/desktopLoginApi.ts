import { apiFetch } from './apiClient'

export interface DesktopLoginCodeResponse {
  code: string
  expires_in: number
  deep_link: string
}

/** 为当前已登录的浏览器会话申请一个桌面端交接码（cookie 登录态由 apiFetch 自动带上）。 */
export async function requestDesktopCode(deviceId?: string): Promise<DesktopLoginCodeResponse> {
  return apiFetch<DesktopLoginCodeResponse>('/api/auth/desktop/code', {
    method: 'POST',
    body: JSON.stringify({ device_id: deviceId ?? null }),
  })
}
