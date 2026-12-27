export interface MaterialTranslationCache {
  material_id: number
  content: string | null
  title: string | null
  created_at: string | null
  source_chars: number
  segments: number
  stale: boolean
}

export interface MaterialTranslationEvent {
  type: 'start' | 'progress' | 'chunk' | 'note' | 'final' | 'error'
  stage?: string
  total?: number
  done?: number
  index?: number
  content?: string
  note?: { id: number; title: string }
  message?: string
}

/** English-dominant (letters >> CJK) materials get the translation button. */
export function isEnglishDominantText(text: string): boolean {
  if (!text) return false
  const latin = (text.match(/[A-Za-z]/g) ?? []).length
  const cjk = (text.match(/[\u3400-\u9fff]/g) ?? []).length
  return latin >= 200 && latin > cjk * 4
}

export async function fetchMaterialTranslation(materialId: number): Promise<MaterialTranslationCache> {
  const res = await fetch(`/api/materials/${materialId}/translation`, {
    method: 'GET',
    credentials: 'include',
    headers: { Accept: 'application/json' },
  })
  if (!res.ok) throw new Error(`翻译缓存读取失败（${res.status}）`)
  return (await res.json()) as MaterialTranslationCache
}

export async function streamMaterialTranslation(opts: {
  materialId: number
  signal?: AbortSignal
  onEvent: (event: MaterialTranslationEvent) => void
}): Promise<void> {
  const res = await fetch(`/api/materials/${opts.materialId}/translation`, {
    method: 'POST',
    credentials: 'include',
    headers: { Accept: 'text/event-stream' },
    signal: opts.signal,
  })
  if (!res.ok || !res.body) {
    throw new Error(`翻译请求失败（${res.status}）`)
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
          opts.onEvent(JSON.parse(payload) as MaterialTranslationEvent)
        } catch {
          // Ignore partial JSON chunks.
        }
      }
      cut = buffer.indexOf('\n\n')
    }
  }
}
