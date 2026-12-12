export interface PosterResult {
  available: boolean
  cached: boolean
  url: string
  width: number
  height: number
}

/** POST 生成与 GET 预览、下载共用同一个 URL（会话 Cookie 随请求携带）。 */
export function posterUrl(materialId: number, section: number): string {
  return `/api/materials/${materialId}/poster?section=${section}`
}

export interface PosterSection {
  index: number
  title: string
  chars: number
}

/** 章节表来自后端同一套切分，前端不再自己数序号。 */
export async function listPosterSections(materialId: number): Promise<PosterSection[]> {
  const res = await fetch(`/api/materials/${materialId}/poster/sections`, {
    credentials: 'include',
    headers: { Accept: 'application/json' },
  })
  const payload = await res.json().catch(() => null)
  if (!res.ok) throw new Error(errorMessage(payload, res.status))
  const rows = (payload as { sections?: unknown })?.sections
  if (!Array.isArray(rows)) return []
  return rows.filter((row): row is PosterSection => !!row && typeof (row as PosterSection).index === 'number')
}

function errorMessage(payload: unknown, status: number): string {
  if (payload && typeof payload === 'object' && 'detail' in payload) {
    const detail = (payload as { detail?: unknown }).detail
    if (typeof detail === 'string' && detail.trim()) return detail
    if (detail && typeof detail === 'object' && 'message' in detail) {
      const message = (detail as { message?: unknown }).message
      if (typeof message === 'string' && message.trim()) return message
    }
  }
  return `海报生成失败（${status}）`
}

export async function generatePoster(materialId: number, section: number): Promise<PosterResult> {
  const res = await fetch(posterUrl(materialId, section), {
    method: 'POST',
    credentials: 'include',
    headers: { Accept: 'application/json' },
  })
  const payload = await res.json().catch(() => null)
  if (!res.ok) {
    throw new Error(errorMessage(payload, res.status))
  }
  if (!payload || typeof payload !== 'object') {
    throw new Error('海报生成失败：服务端没有返回结果')
  }
  return payload as PosterResult
}
