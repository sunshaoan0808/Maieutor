import type { OutlineEntry } from './materialModel'

export function normalizeMatchText(value: string): string {
  return value.toLocaleLowerCase().replace(/[^\p{L}\p{N}]/gu, '')
}

export function scrollToOutlineEntry(
  root: HTMLElement | null,
  entry: OutlineEntry,
  totalLength: number,
  behavior: ScrollBehavior = 'smooth',
): boolean {
  if (!root) return false
  if (entry.headingIndex !== null) {
    const headings = root.querySelectorAll<HTMLElement>('h1[id], h2[id], h3[id], h4[id]')
    const target = headings[entry.headingIndex]
    if (target) {
      target.scrollIntoView?.({ block: 'start', behavior })
      return true
    }
  } else {
    // PDF 前置目录页会把章节名连同页码再印一遍（「1.3 … /6」）。从后往前找标题，
    // 命中正文那一处，而不是停在扉页的目录行。
    const wanted = normalizeMatchText(entry.text.replace(/\s*\/\s*\d+$/, ''))
    if (wanted) {
      const headings = root.querySelectorAll<HTMLElement>('article h1, article h2, article h3, article h4, article h5')
      for (let i = headings.length - 1; i >= 0; i -= 1) {
        const candidate = normalizeMatchText(headings[i].textContent ?? '')
        // 版面上的小节名可能被追页号（「3.1　钢网的设计（6）」），按前缀也算命中。
        if (candidate === wanted || candidate.startsWith(wanted)) {
          headings[i].scrollIntoView?.({ block: 'start', behavior })
          return true
        }
      }
    }
    const expected = normalizeMatchText(entry.text)
    if (expected) {
      const blocks = root.querySelectorAll<HTMLElement>('article p, article li, article h1, article h2, article h3, article h4')
      for (const el of blocks) {
        const candidate = normalizeMatchText(el.textContent ?? '')
        if (candidate === expected || candidate.startsWith(expected)) {
          el.scrollIntoView?.({ block: 'start', behavior })
          return true
        }
      }
    }
  }
  if (totalLength > 0 && entry.offset >= 0) {
    const top = (entry.offset / totalLength) * root.scrollHeight
    if (typeof root.scrollTo === 'function') {
      root.scrollTo({ top, behavior })
    } else {
      root.scrollTop = top
    }
    return true
  }
  return false
}

export function closestMaterialProseBody(node: Node | null, root: HTMLElement): HTMLElement | null {
  const el = node instanceof HTMLElement ? node : node?.parentElement ?? null
  const found = el?.closest<HTMLElement>('[data-material-prose-body="true"]') ?? null
  return found && root.contains(found) ? found : null
}

interface ReadingPosition {
  offset: number
  percent: number
  chapter_title: string | null
}

/**
 * The body is rendered as one continuous text block, so scroll position maps
 * back onto character offsets by ratio. Good enough to resume reading, and it
 * never needs the rendered text to be measured node by node.
 */
export function measureReadingPosition(
  el: HTMLElement | null,
  contentLength: number,
  outline: OutlineEntry[],
): ReadingPosition {
  const height = el?.scrollHeight ?? 0
  const top = el?.scrollTop ?? 0
  const ratio = height > 0 ? Math.min(1, Math.max(0, top / height)) : 0
  const offset = contentLength > 0 ? Math.min(contentLength, Math.round(ratio * contentLength)) : 0
  let chapter: string | null = null
  for (const entry of outline) {
    if (entry.offset > offset) break
    chapter = entry.text.trim() || chapter
  }
  return { offset, percent: Math.round(ratio * 1000) / 10, chapter_title: chapter }
}

export function scrollReaderToOffset(
  el: HTMLElement | null,
  offset: number,
  contentLength: number,
  behavior: ScrollBehavior = 'smooth',
): boolean {
  if (!el) return false
  const top = (Math.max(0, offset) / Math.max(1, contentLength)) * el.scrollHeight
  if (typeof el.scrollTo === 'function') {
    el.scrollTo({ top, behavior })
  } else {
    el.scrollTop = top
  }
  return true
}

const SEARCH_HIT_ATTRIBUTE = 'data-material-search-hit'
/** 插图题注（图 1-2 …）不是章节标题，进正文但不进目录。 */
export const FIGURE_CAPTION_LINE = /^图\s*\d{1,3}\s*[-–—]\s*\d{1,3}/

function searchRangeFor(root: HTMLElement, offset: number, query: string): Range | null {
  const term = query.trim()
  if (!term) return null
  const body = root.querySelector<HTMLElement>('[data-material-prose-body="true"]') ?? root
  const walker = document.createTreeWalker(body, NodeFilter.SHOW_TEXT)
  const segments: Array<{ node: Text; start: number; end: number }> = []
  let total = 0
  let current = walker.nextNode()
  while (current) {
    const node = current as Text
    const value = node.nodeValue ?? ''
    if (value) {
      segments.push({ node, start: total, end: total + value.length })
      total += value.length
    }
    current = walker.nextNode()
  }
  if (!segments.length) return null

  if (Number.isSafeInteger(offset) && offset >= 0) {
    const segment = segments.find(item => offset >= item.start && offset < item.end)
    if (segment) {
      const local = offset - segment.start
      const candidate = (segment.node.nodeValue ?? '').slice(local, local + term.length)
      if (candidate.toLocaleLowerCase() === term.toLocaleLowerCase()) {
        const range = document.createRange()
        range.setStart(segment.node, local)
        range.setEnd(segment.node, local + term.length)
        return range
      }
    }
  }

  // Offsets come from the canonical text; extraction/stripping can move the
  // rendered text (PDF blocks drop running headers, page marks shrink). Pick the
  // occurrence closest to the requested offset instead of the first one so hit #N
  // does not jump to hit #1.
  const matches: Array<{ node: Text; index: number; position: number }> = []
  for (const segment of segments) {
    const value = segment.node.nodeValue ?? ''
    const haystack = value.toLocaleLowerCase()
    const needle = term.toLocaleLowerCase()
    let cursor = 0
    while (cursor <= haystack.length) {
      const at = haystack.indexOf(needle, cursor)
      if (at < 0) break
      matches.push({ node: segment.node, index: at, position: segment.start + at })
      cursor = at + Math.max(1, needle.length)
    }
  }
  if (!matches.length) return null
  const anchor = Number.isSafeInteger(offset) && offset >= 0 ? offset : 0
  const best = matches.reduce((acc, item) =>
    Math.abs(item.position - anchor) < Math.abs(acc.position - anchor) ? item : acc,
  )
  const range = document.createRange()
  range.setStart(best.node, best.index)
  range.setEnd(best.node, best.index + term.length)
  return range
}

export function highlightSearchHit(root: HTMLElement, offset: number, query: string): (() => void) | null {
  const range = searchRangeFor(root, offset, query)
  if (!range || range.collapsed) return null
  const mark = document.createElement('mark')
  mark.setAttribute(SEARCH_HIT_ATTRIBUTE, 'true')
  mark.style.background = 'var(--mx-warning-soft, rgba(224, 175, 76, 0.35))'
  mark.style.color = 'var(--mx-text, inherit)'
  mark.style.borderRadius = '3px'
  mark.style.padding = '0 0.04em'
  try {
    range.surroundContents(mark)
  } catch {
    return null
  }
  mark.scrollIntoView?.({ block: 'center', behavior: 'smooth' })
  return () => {
    const parent = mark.parentNode
    if (!parent) return
    while (mark.firstChild) parent.insertBefore(mark.firstChild, mark)
    parent.removeChild(mark)
    parent.normalize()
  }
}

/** Locate the spoken sentence inside the prose body for the CSS Highlight API.
 *  Markdown 会把一句话拆进多个文本节点，且浏览器 innerText 与 DOM 空白不一致，
 *  所以这里先拼出连续文本（带节点偏移表），并同时尝试去空白归一化后的匹配。 */
export function speechHighlightRange(root: HTMLElement, sentence: string): Range | null {
  const wanted = sentence.trim()
  if (!wanted) return null
  const body = root.querySelector<HTMLElement>('[data-material-prose-body="true"]')
  if (!body) return null
  const walker = document.createTreeWalker(body, NodeFilter.SHOW_TEXT)
  const nodes: Text[] = []
  let current = walker.nextNode()
  while (current) {
    nodes.push(current as Text)
    current = walker.nextNode()
  }
  const raw = nodes.map(node => node.nodeValue ?? '').join('')
  const makeRange = (start: number, end: number): Range | null => {
    let offset = 0
    let startNode: Text | null = null
    let startOffset = 0
    let endNode: Text | null = null
    let endOffset = 0
    for (const node of nodes) {
      const len = (node.nodeValue ?? '').length
      if (!startNode && start + 1 <= offset + len) {
        startNode = node
        startOffset = start - offset
      }
      if (!endNode && end + 1 <= offset + len) {
        endNode = node
        endOffset = end - offset
        break
      }
      offset += len
    }
    if (!startNode || !endNode) return null
    const range = document.createRange()
    range.setStart(startNode, Math.max(0, startOffset))
    range.setEnd(endNode, Math.max(0, endOffset))
    return range
  }
  const exact = raw.indexOf(wanted)
  if (exact >= 0) return makeRange(exact, exact + wanted.length)
  // 空白归一化匹配：把 DOM 里的换行/连续空格压成单空格，再用映射回真实偏移。
  const map: number[] = []
  let compact = ''
  let lastSpace = false
  for (let i = 0; i < raw.length; i += 1) {
    const ch = raw[i]
    const isSpace = ch === ' ' || ch === '\n' || ch === '\t' || ch === '\u00a0'
    if (isSpace) {
      if (lastSpace) continue
      lastSpace = true
      compact += ' '
      map.push(i)
      continue
    }
    lastSpace = false
    compact += ch
    map.push(i)
  }
  const compactWanted = wanted.replace(/\s+/g, ' ')
  const hit = compact.indexOf(compactWanted)
  if (hit < 0) return null
  const start = map[hit]
  const end = map[hit + compactWanted.length - 1] + 1
  return makeRange(start, end)
}

const epubSectionKey = (materialId: number) => `maieutor:epub:section:${materialId}`

export function readEpubSection(materialId: number): number {
  try {
    const value = Number(localStorage.getItem(epubSectionKey(materialId)))
    return Number.isFinite(value) && value > 0 ? Math.floor(value) : 0
  } catch {
    // Safari 隐私模式会禁 localStorage，读不到就从第一节开始
    return 0
  }
}

export function writeEpubSection(materialId: number, sectionIndex: number): void {
  try {
    localStorage.setItem(epubSectionKey(materialId), String(Math.max(0, Math.floor(sectionIndex))))
  } catch {
    /* 存不了就算了，不打断阅读 */
  }
}
