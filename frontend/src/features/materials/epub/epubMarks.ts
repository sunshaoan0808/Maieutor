/**
 * epubMarks —— EPUB iframe 里的选区与高亮渲染。
 *
 * foliate-js（MIT）的 epubcfi 负责 Range ↔ CFI 的双向转换；高亮绘制走
 * CSS Custom Highlight API（Chromium 105+ / Android WebView 现代版本），
 * 因为它不改 DOM —— 一旦包 <mark> 就会打乱 CFI 的元素序号，后续定位全错。
 * 颜色靠 `::highlight(material-marks-<color>)` 伪元素，按颜色分组注册。
 */
import { fromRange, parse, toRange } from '../../../../vendor/foliate-js/epubcfi.js'

export interface EpubSelection {
  /** 选中原文（最多 320 字） */
  text: string
  /** 章节内 CFI，跨章节时可能为空 */
  cfi: string | null
  /** spine 序号 */
  spine: number
  /** 选区前后片段，正文换版本时兜底重定位 */
  prefix: string
  suffix: string
}

export interface EpubMarkPaint {
  id: number
  /** 该标记所属 spine 序号；null 表示全书通用 */
  spine?: number | null
  cfi: string | null
  color: string
  /** 章节内比例，CFI 缺失时用近似文本查找 */
  fraction?: number
  quote?: string
}

/** 高亮 registry 名前缀，后面接颜色名。 */
export const HL_PREFIX = 'material-marks'

/** 该 document 是否支持 CSS Custom Highlight（不支持时高亮不可见，UI 层会提示）。 */
export function supportsHighlights(doc: Document): boolean {
  return highlightRegistry(doc) !== null
}

function highlightRegistry(doc: Document): HighlightRegistry | null {
  const win = doc.defaultView as unknown as { CSS?: { highlights?: HighlightRegistry } } | null
  return win?.CSS?.highlights ?? null
}

function makeHighlight(ranges: Range[]): Highlight | null {
  const ctor = (globalThis as unknown as { Highlight?: new (...r: Range[]) => Highlight }).Highlight
  if (!ctor) return null
  try {
    return new ctor(...ranges)
  } catch {
    return null
  }
}

function sanitizeColor(color: string): string {
  return /^[a-z]{2,16}$/i.test(color) ? color.toLowerCase() : 'amber'
}

/** 清空本阅读器画的所有高亮。 */
export function clearHighlights(doc: Document) {
  const registry = highlightRegistry(doc)
  if (!registry) return
  const keys: string[] = []
  registry.forEach((_, key) => {
    if (key.startsWith(HL_PREFIX)) keys.push(key)
  })
  for (const key of keys) registry.delete(key)
}

/** 把 locator 里的 CFI 还原成 Range；失败返回 null（老数据或换版本后失效）。 */
export function rangeFromCfi(doc: Document, cfi: string | null): Range | null {
  if (!cfi) return null
  try {
    return toRange(doc, parse(cfi)) ?? null
  } catch {
    return null
  }
}

/**
 * 绘制一组高亮。返回成功绘制的 id 集合，供 UI 标出「哪些没渲染出来」。
 */
export function paintHighlights(doc: Document, marks: EpubMarkPaint[]): Set<number> {
  const registry = highlightRegistry(doc)
  const painted = new Set<number>()
  if (!registry) return painted

  clearHighlights(doc)

  const byColor = new Map<string, Range[]>()
  for (const mark of marks) {
    const range = rangeFromCfi(doc, mark.cfi) ?? rangeFromQuote(doc, mark.quote, mark.fraction)
    if (!range) continue
    const color = sanitizeColor(mark.color)
    const list = byColor.get(color)
    if (list) list.push(range)
    else byColor.set(color, [range])
    painted.add(mark.id)
  }

  for (const [color, ranges] of byColor) {
    const highlight = makeHighlight(ranges)
    if (highlight) registry.set(`${HL_PREFIX}-${color}`, highlight)
  }
  return painted
}

/**
 * CFI 失效时的兜底：在章节正文里找引文首次出现的位置。只用于渲染，不写库。
 */
export function rangeFromQuote(doc: Document, quote?: string, fraction?: number): Range | null {
  const body = doc.body
  if (!body) return null
  const haystack = body.textContent ?? ''
  if (!haystack) return null

  let index = -1
  let length = 1
  if (quote && quote.length >= 4) {
    index = haystack.indexOf(quote.slice(0, Math.min(quote.length, 48)))
    length = Math.min(quote.length, 120)
  }
  if (index < 0 && typeof fraction === 'number' && fraction >= 0 && fraction <= 1) {
    index = Math.floor(haystack.length * fraction)
    length = 1
  }
  if (index < 0) return null

  const walker = doc.createTreeWalker(body, NodeFilter.SHOW_TEXT)
  let seen = 0
  let node = walker.nextNode() as Text | null
  while (node) {
    const len = node.data.length
    if (index < seen + len) {
      const offset = index - seen
      const range = doc.createRange()
      range.setStart(node, Math.min(offset, len))
      range.setEnd(node, Math.min(offset + length, len))
      return range
    }
    seen += len
    node = walker.nextNode() as Text | null
  }
  return null
}

/** 从当前选区生成 locator 需要的数据；选区不在本 iframe 内返回 null。 */
export function readSelection(doc: Document, spine: number): EpubSelection | null {
  const selection = doc.getSelection?.()
  if (!selection || selection.isCollapsed || selection.rangeCount === 0) return null
  const range = selection.getRangeAt(0)
  const text = selection.toString().replace(/\s+/g, ' ').trim()
  if (text.length < 1) return null

  let cfi: string | null = null
  try {
    cfi = fromRange(range) ?? null
  } catch {
    cfi = null
  }

  const { prefix, suffix } = selectionAffixes(range)
  return { text: text.slice(0, 320), cfi, spine, prefix, suffix }
}

function selectionAffixes(range: Range) {
  const container = range.startContainer
  const text = container.textContent ?? ''
  const start = range.startOffset
  const end = range.endOffset
  const prefix = text.slice(Math.max(0, start - 40), start).replace(/\s+/g, ' ').trim()
  const suffix = text.slice(end, end + 40).replace(/\s+/g, ' ').trim()
  return { prefix, suffix }
}
