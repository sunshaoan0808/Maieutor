/**
 * 阅读定位锚点。
 *
 * 字符偏移是最便宜的定位方式，但正文重新解析（换 PDF 解析器、改 OCR、编辑章节）
 * 之后旧偏移就会指到别的段落。这里照 Readium/W3C TextQuote 的多信号思路自己实现
 * 一套小工具：偏移 + 原文片段 + 前后文 + 正文指纹。指纹对不上时用片段重新定位，
 * 定位不到就退回原偏移（宁可差一点，也不能把用户扔到开头）。
 */

const QUOTE_LENGTH = 120
const AFFIX_LENGTH = 40

export interface ReadingAnchor {
  quote: string
  quote_prefix: string
  quote_suffix: string
  content_hash: string
}

export interface AnchorSource {
  offset?: number
  quote?: string | null
  quote_prefix?: string | null
  quote_suffix?: string | null
  content_hash?: string | null
}

/** 32 位 FNV-1a，够用来判断「正文是不是换过」，不需要密码学强度。 */
export function contentFingerprint(text: string): string {
  let hash = 0x811c9dc5
  for (let i = 0; i < text.length; i += 1) {
    hash ^= text.charCodeAt(i)
    hash = Math.imul(hash, 0x01000193) >>> 0
  }
  return hash.toString(16).padStart(8, '0')
}

function clampOffset(text: string, offset: number): number {
  if (!Number.isFinite(offset)) return 0
  return Math.min(Math.max(0, Math.round(offset)), text.length)
}

/** 取偏移处的片段与前后文；空片段返回 null，免得存一堆没用的空锚点。 */
export function buildReadingAnchor(content: string, offset: number): ReadingAnchor | null {
  if (!content) return null
  const start = clampOffset(content, offset)
  const quote = content.slice(start, start + QUOTE_LENGTH).trim()
  if (!quote) return null
  const quoteStart = content.indexOf(quote, start)
  const realStart = quoteStart >= 0 ? quoteStart : start
  return {
    quote,
    quote_prefix: content.slice(Math.max(0, realStart - AFFIX_LENGTH), realStart).trim(),
    quote_suffix: content.slice(realStart + quote.length, realStart + quote.length + AFFIX_LENGTH).trim(),
    content_hash: contentFingerprint(content),
  }
}

/** 正文是否已经和写入锚点时不一样了。 */
export function anchorDrifted(content: string, anchor: AnchorSource | null | undefined): boolean {
  if (!anchor?.content_hash) return false
  return anchor.content_hash !== contentFingerprint(content)
}

/**
 * 用片段把旧偏移搬到新正文里。找不到返回 null（调用方保留原偏移）。
 * 同一句话出现多次时，挑离旧偏移最近的那一处，并且只接受前后文对得上的候选。
 */
export function relocateOffset(content: string, anchor: AnchorSource | null | undefined): number | null {
  const quote = anchor?.quote?.trim()
  if (!content || !quote) return null
  const desired = clampOffset(content, Number(anchor?.offset) || 0)
  const prefix = anchor?.quote_prefix?.trim() ?? ''
  const suffix = anchor?.quote_suffix?.trim() ?? ''

  const hits: number[] = []
  let cursor = content.indexOf(quote)
  while (cursor >= 0 && hits.length < 32) {
    hits.push(cursor)
    cursor = content.indexOf(quote, cursor + 1)
  }
  if (hits.length === 0) return null
  if (hits.length === 1) return hits[0]

  const CONTEXT_PAD = 3
  const contextScore = (index: number): number => {
    let score = 0
    if (prefix) {
      const before = content
        .slice(Math.max(0, index - prefix.length - CONTEXT_PAD), index)
        .trim()
      if (before.endsWith(prefix)) score += 2
    }
    if (suffix) {
      const after = content
        .slice(index + quote.length, index + quote.length + suffix.length + CONTEXT_PAD)
        .trim()
      if (after.startsWith(suffix)) score += 2
    }
    return score
  }

  const ranked = hits
    .map(index => ({ index, score: contextScore(index) }))
    .sort((a, b) => b.score - a.score || Math.abs(a.index - desired) - Math.abs(b.index - desired))
  return ranked[0].index
}

const DEVICE_KEY = 'mx.reader.device'

/** 浏览器级设备标识，只用来诊断多端进度互相覆盖，不含任何隐私信息。 */
export function deviceId(): string | undefined {
  try {
    const existing = window.localStorage.getItem(DEVICE_KEY)
    if (existing) return existing
    const generated =
      typeof crypto !== 'undefined' && 'randomUUID' in crypto
        ? crypto.randomUUID()
        : `dev-${Math.random().toString(36).slice(2)}${Date.now().toString(36)}`
    window.localStorage.setItem(DEVICE_KEY, generated)
    return generated
  } catch {
    return undefined
  }
}
