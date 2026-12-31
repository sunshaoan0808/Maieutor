export type DeepreadMode = 'single' | 'concat' | 'summary'

export interface DeepreadEvent {
  type: 'start' | 'progress' | 'note' | 'final' | 'error'
  stage?: string
  total?: number
  sections?: number
  done?: number
  mode?: DeepreadMode
  note?: { id: number; title: string }
  content?: string
  message?: string
}

export interface DeepreadCache {
  note_id: number | null
  title: string | null
  content: string | null
  mode: DeepreadMode | null
  created_at: string | null
  calls: number | null
  failed: number | null
  stale: boolean
}

/** 读取已落库的精读成品；没有成品时后端返回 note_id=null 的空壳（200）。 */
export async function fetchDeepreadCache(opts: {
  materialId: number
  mode?: DeepreadMode
}): Promise<DeepreadCache> {
  const query = opts.mode ? `?mode=${opts.mode}` : ''
  const res = await fetch(`/api/deepread/${opts.materialId}${query}`, {
    method: 'GET',
    credentials: 'include',
    headers: { Accept: 'application/json' },
  })
  if (!res.ok) throw new Error(`精读成品读取失败（${res.status}）`)
  return (await res.json()) as DeepreadCache
}

/** 逐章精读是 SSE 长流：按段推 done/total，最后给成品正文与落库的笔记 id。 */
export async function streamDeepread(opts: {
  materialId: number
  mode: DeepreadMode
  signal?: AbortSignal
  onEvent: (event: DeepreadEvent) => void
}): Promise<void> {
  // 与 apiClient 一致：同源相对路径 + Cookie 会话，不碰 localStorage token
  const res = await fetch(`/api/deepread/${opts.materialId}?mode=${opts.mode}`, {
    method: 'POST',
    credentials: 'include',
    headers: { Accept: 'text/event-stream' },
    signal: opts.signal,
  })
  if (!res.ok || !res.body) {
    throw new Error(`精读请求失败（${res.status}）`)
  }
  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    let cut = buffer.indexOf('\n\n')
    while (cut >= 0) {
      const chunk = buffer.slice(0, cut)
      buffer = buffer.slice(cut + 2)
      for (const line of chunk.split('\n')) {
        if (!line.startsWith('data:')) continue
        const payload = line.slice(5).trim()
        if (!payload || payload === '[DONE]') continue
        try {
          opts.onEvent(JSON.parse(payload) as DeepreadEvent)
        } catch {
          // 半条 JSON 不算错误，忽略即可
        }
      }
      cut = buffer.indexOf('\n\n')
    }
  }
}

export const DEEPREAD_MODES: { id: DeepreadMode; label: string; hint: string }[] = [
  { id: 'single', label: '单段', hint: '一次读完，正文 ≤9000 字时最快' },
  { id: 'concat', label: '连读', hint: '逐章推进并记住前文，长教材用这个' },
  { id: 'summary', label: '汇总', hint: '逐章连读后再汇总成一份总纲' },
]
