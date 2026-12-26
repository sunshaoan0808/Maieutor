import { useCallback, useEffect, useState, type RefObject } from 'react'
import type { SelectionTarget } from '../coach/SelectionPopover'
import { closestMaterialProseBody } from './readerUtils'

export function useMaterialTextSelection(
  containerRef: RefObject<HTMLElement | null>,
  scrollRef: RefObject<HTMLElement | null>,
  enabled: boolean,
): { target: SelectionTarget | null; dismiss: () => void } {
  const [target, setTarget] = useState<SelectionTarget | null>(null)
  const dismiss = useCallback(() => setTarget(null), [])

  useEffect(() => {
    if (!enabled) {
      setTarget(null)
      return
    }
    let raf = 0
    const evaluate = () => {
      const container = containerRef.current
      if (!container) return
      const sel = window.getSelection()
      if (!sel || sel.isCollapsed || sel.rangeCount === 0) {
        setTarget(null)
        return
      }
      const rawRange = sel.getRangeAt(0)
      const startBody = closestMaterialProseBody(rawRange.startContainer, container)
      const endBody = closestMaterialProseBody(rawRange.endContainer, container)
      const body = startBody ?? endBody
      if (!body) {
        setTarget(null)
        return
      }
      const startIn = body.contains(rawRange.startContainer)
      const endIn = body.contains(rawRange.endContainer)
      let targetRange = rawRange
      if (!startIn || !endIn) {
        const clamped = rawRange.cloneRange()
        if (!startIn && body.firstChild) clamped.setStartBefore(body.firstChild)
        if (!endIn && body.lastChild) clamped.setEndAfter(body.lastChild)
        targetRange = clamped
      }
      const raw = targetRange.toString().replace(/\s+/g, ' ').trim()
      if (raw.length < 2 || raw.length > 1500) {
        setTarget(null)
        return
      }
      let rangeRect = targetRange.getBoundingClientRect()
      if (rangeRect.width === 0 && rangeRect.height === 0) {
        const rects = targetRange.getClientRects()
        if (!rects.length) return
        rangeRect = rects[0]
      }
      const scroller = scrollRef.current
      const minVisibleTop = scroller ? Math.max(8, scroller.getBoundingClientRect().top + 10) : 64
      const capsuleHeight = 44
      const gap = 10
      const canPlaceAbove = rangeRect.top - minVisibleTop >= capsuleHeight + gap
      const placement: 'top' | 'bottom' = canPlaceAbove ? 'top' : 'bottom'
      const top = canPlaceAbove ? rangeRect.top - capsuleHeight - gap : rangeRect.bottom + gap
      const left = rangeRect.left + rangeRect.width / 2
      const term = raw.length <= 36 ? raw : `${raw.slice(0, 36)}…`
      setTarget({ text: raw, term, top, left, placement })
    }

    const schedule = (event: Event) => {
      const node = event.target as HTMLElement | null
      if (node?.closest?.('[data-side-pick-popover]')) return
      if (event.type === 'keyup') {
        const key = (event as KeyboardEvent).key
        if (key === 'Escape') return
        if (node && ['INPUT', 'TEXTAREA'].includes(node.tagName)) return
      }
      window.cancelAnimationFrame(raf)
      raf = window.requestAnimationFrame(evaluate)
    }

    document.addEventListener('mouseup', schedule)
    document.addEventListener('touchend', schedule)
    document.addEventListener('keyup', schedule)
    // Android long-press selections frequently settle without any mouseup or
    // touchend (the handles are dragged, then released outside the document).
    // selectionchange is the only reliable signal there; debounce it so dragging
    // a handle does not reopen the capsule on every frame.
    let settle = 0
    const scheduleFromSelection = () => {
      const container = containerRef.current
      if (!container) return
      const sel = window.getSelection()
      if (!sel || sel.isCollapsed || sel.rangeCount === 0) return
      const range = sel.getRangeAt(0)
      if (
        !closestMaterialProseBody(range.startContainer, container)
        && !closestMaterialProseBody(range.endContainer, container)
      ) return
      window.clearTimeout(settle)
      settle = window.setTimeout(() => {
        window.cancelAnimationFrame(raf)
        raf = window.requestAnimationFrame(evaluate)
      }, 400)
    }
    document.addEventListener('selectionchange', scheduleFromSelection)
    return () => {
      window.cancelAnimationFrame(raf)
      window.clearTimeout(settle)
      document.removeEventListener('mouseup', schedule)
      document.removeEventListener('touchend', schedule)
      document.removeEventListener('keyup', schedule)
      document.removeEventListener('selectionchange', scheduleFromSelection)
    }
  }, [containerRef, scrollRef, enabled])

  return { target, dismiss }
}
