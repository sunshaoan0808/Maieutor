import { useEffect, type RefObject } from 'react'
import type { MaterialHighlight } from '../../services/highlightApi'

const MARK_ATTRIBUTE = 'data-material-highlight-mark'
const HIGHLIGHT_ID_ATTRIBUTE = 'data-highlight-id'

interface HighlightLayerProps {
  containerRef: RefObject<HTMLElement | null>
  highlights: MaterialHighlight[]
  onRemove?: (highlightId: number) => void
  onSelect?: (highlight: MaterialHighlight) => void
}

interface TextSegment {
  node: Text
  start: number
  end: number
}

function proseRoots(container: HTMLElement): HTMLElement[] {
  const roots = Array.from(
    container.querySelectorAll<HTMLElement>('[data-material-prose-body="true"]'),
  )
  return roots.length ? roots : [container]
}

function clearMarks(container: HTMLElement): void {
  container.querySelectorAll<HTMLElement>(`mark[${MARK_ATTRIBUTE}]`).forEach(mark => {
    const parent = mark.parentNode
    if (!parent) return
    while (mark.firstChild) parent.insertBefore(mark.firstChild, mark)
    parent.removeChild(mark)
    parent.normalize()
  })
}

function collectTextSegments(container: HTMLElement): TextSegment[] {
  const segments: TextSegment[] = []
  let offset = 0
  for (const root of proseRoots(container)) {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT)
    let current = walker.nextNode()
    while (current) {
      const node = current as Text
      const value = node.nodeValue ?? ''
      const blocked = node.parentElement?.closest(
        `script, style, mark[${MARK_ATTRIBUTE}]`,
      )
      if (value && !blocked) {
        segments.push({ node, start: offset, end: offset + value.length })
        offset += value.length
      }
      current = walker.nextNode()
    }
  }
  return segments
}

function normalizeWithMap(segments: TextSegment[]): { text: string; map: number[] } {
  let text = ''
  const map: number[] = []
  let lastWasSpace = false
  for (const segment of segments) {
    const value = segment.node.nodeValue ?? ''
    for (let index = 0; index < value.length; index += 1) {
      const char = value[index]
      if (/\s/.test(char)) {
        if (!lastWasSpace && text.length > 0) {
          text += ' '
          map.push(segment.start + index)
          lastWasSpace = true
        }
        continue
      }
      text += char
      map.push(segment.start + index)
      lastWasSpace = false
    }
  }
  return { text, map }
}

function boundaryAt(segments: TextSegment[], position: number): { node: Text; offset: number } | null {
  for (const segment of segments) {
    if (position >= segment.start && position <= segment.end) {
      return { node: segment.node, offset: Math.min(position - segment.start, segment.end - segment.start) }
    }
  }
  return null
}

/** 把「正文字符偏移」落到真实像素位置：先在渲染出来的文本节点里定位，
 *  量不到再退回比例估算。单纯按 offset/contentLength*scrollHeight 估在图多的章节会偏
 *  （图占像素不占字符），书签、标记、续读跳转都得用文本定位才对得上。 */
export function scrollContainerToCharOffset(
  container: HTMLElement | null,
  position: number,
): boolean {
  if (!container) return false
  try {
    const segments = collectTextSegments(container)
    const hit = boundaryAt(segments, Math.max(0, position))
    if (!hit) return false
    const length = hit.node.nodeValue?.length ?? 0
    const range = document.createRange()
    range.setStart(hit.node, Math.min(hit.offset, length))
    range.setEnd(hit.node, Math.min(hit.offset + 1, length))
    // jsdom 没有 Range.getBoundingClientRect，量不到就交给比例估算兜底。
    const rect = typeof range.getBoundingClientRect === 'function' ? range.getBoundingClientRect() : null
    if (!rect) return false
    const box = container.getBoundingClientRect()
    if (!rect.height && !rect.top && !rect.bottom) return false
    container.scrollTop += rect.top - box.top - Math.max(56, box.height * 0.16)
    return true
  } catch {
    return false
  }
}

function applyMark(range: Range, highlight: MaterialHighlight): void {
  const mark = document.createElement('mark')
  mark.setAttribute(MARK_ATTRIBUTE, 'true')
  mark.setAttribute(HIGHLIGHT_ID_ATTRIBUTE, String(highlight.id))
  mark.setAttribute('title', '点击取消高亮')
  mark.style.background = 'var(--mx-evidence-mark, rgba(224, 175, 76, 0.42))'
  mark.style.color = 'var(--mx-text, inherit)'
  mark.style.borderRadius = '3px'
  mark.style.padding = '0 0.04em'
  mark.style.cursor = 'pointer'
  try {
    range.surroundContents(mark)
  } catch {
    const fragment = range.extractContents()
    mark.appendChild(fragment)
    range.insertNode(mark)
  }
}

export function HighlightLayer({
  containerRef,
  highlights,
  onRemove,
  onSelect,
}: HighlightLayerProps) {
  useEffect(() => {
    const container = containerRef.current
    if (!container) return
    clearMarks(container)
    if (!highlights.length) return () => clearMarks(container)

    const segments = collectTextSegments(container)
    if (!segments.length) return () => clearMarks(container)

    const normalized = normalizeWithMap(segments)
    const cursors = new Map<string, number>()
    const matches: Array<{ highlight: MaterialHighlight; start: number; end: number }> = []
    for (const highlight of highlights) {
      const quote = (highlight.quote ?? '').replace(/\s+/g, ' ').trim()
      if (!quote) continue
      const from = cursors.get(quote) ?? 0
      const index = normalized.text.indexOf(quote, from)
      if (index < 0) continue
      const start = normalized.map[index]
      const end = normalized.map[index + quote.length - 1] + 1
      cursors.set(quote, index + quote.length)
      matches.push({ highlight, start, end })
    }

    // Apply from the end backwards so earlier ranges keep their offsets while
    // later text nodes are split by newly inserted marks.
    matches.sort((a, b) => b.start - a.start)
    for (const match of matches) {
      const start = boundaryAt(segments, match.start)
      const end = boundaryAt(segments, match.end)
      if (!start || !end) continue
      const range = document.createRange()
      range.setStart(start.node, start.offset)
      range.setEnd(end.node, end.offset)
      if (range.collapsed) continue
      applyMark(range, match.highlight)
    }

    return () => clearMarks(container)
  }, [containerRef, highlights])

  useEffect(() => {
    const container = containerRef.current
    if (!container) return
    const handleClick = (event: MouseEvent) => {
      const target = event.target as HTMLElement | null
      const mark = target?.closest<HTMLElement>(`mark[${MARK_ATTRIBUTE}]`)
      if (!mark || !container.contains(mark)) return
      const highlightId = Number(mark.getAttribute(HIGHLIGHT_ID_ATTRIBUTE))
      if (!Number.isSafeInteger(highlightId)) return
      const highlight = highlights.find(item => item.id === highlightId)
      if (onSelect && highlight) {
        onSelect(highlight)
        return
      }
      onRemove?.(highlightId)
    }
    container.addEventListener('click', handleClick)
    return () => container.removeEventListener('click', handleClick)
  }, [containerRef, highlights, onRemove, onSelect])

  return null
}
