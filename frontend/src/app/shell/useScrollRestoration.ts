import { useLayoutEffect, useRef } from 'react'
import { useLocation, useNavigationType } from 'react-router-dom'

const MAX_SCROLL_ENTRIES = 40
const scrollPositions = new Map<string, number>()

function saveScrollPosition(key: string, top: number) {
  if (scrollPositions.has(key)) scrollPositions.delete(key)
  scrollPositions.set(key, top)
  while (scrollPositions.size > MAX_SCROLL_ENTRIES) {
    const oldest = scrollPositions.keys().next().value
    if (oldest === undefined) break
    scrollPositions.delete(oldest)
  }
}

export function clearScrollPositions() {
  scrollPositions.clear()
}

/**
 * Restores `#mx-scroll` position synchronously before paint on POP navigation,
 * respects URL `#hash` targets first, and resets to top only on PUSH/REPLACE
 * when entering a new pathname. Capped at 40 entries to bound memory.
 */
export function useScrollRestoration(containerId = 'mx-scroll') {
  const { key, pathname, search, hash } = useLocation()
  const navType = useNavigationType()
  const entryKey = `${key}:${pathname}${search}`
  const prevPathnameRef = useRef<string | null>(null)

  useLayoutEffect(() => {
    const el = document.getElementById(containerId)
    if (!el) return

    let userScrolled = false
    const onScroll = () => {
      userScrolled = true
      saveScrollPosition(entryKey, el.scrollTop)
    }
    el.addEventListener('scroll', onScroll, { passive: true })

    let rafId: number | null = null
    const pathnameChanged = prevPathnameRef.current !== null && prevPathnameRef.current !== pathname
    prevPathnameRef.current = pathname

    const scrollToHash = (): boolean => {
      if (!hash) return false
      let rawId = hash.slice(1)
      try {
        rawId = decodeURIComponent(rawId)
      } catch {
        /* keep raw hash id if malformed */
      }
      if (!rawId) return false
      const target = document.getElementById(rawId)
      if (!target) return false
      target.scrollIntoView({ block: 'start' })
      return true
    }

    if (hash) {
      if (!scrollToHash()) {
        rafId = requestAnimationFrame(() => {
          rafId = null
          if (!userScrolled) scrollToHash()
        })
      }
    } else if (navType === 'POP') {
      const saved = scrollPositions.get(entryKey)
      if (saved !== undefined) {
        el.scrollTop = saved
        // Retry once after Suspense/lazy route content lays out if scrollHeight wasn't ready yet.
        if (el.scrollTop < saved) {
          rafId = requestAnimationFrame(() => {
            rafId = null
            if (!userScrolled) el.scrollTop = saved
          })
        }
      }
    } else if (pathnameChanged) {
      el.scrollTop = 0
    }

    return () => {
      if (rafId !== null) cancelAnimationFrame(rafId)
      el.removeEventListener('scroll', onScroll)
      if (!userScrolled) {
        saveScrollPosition(entryKey, el.scrollTop)
      }
    }
  }, [containerId, entryKey, hash, navType, pathname])
}
