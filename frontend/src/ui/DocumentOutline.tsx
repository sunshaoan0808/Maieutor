import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode, type RefObject } from 'react'
import { ListTree } from 'lucide-react'
import { outlineOf, type OutlineEntry } from '../features/materials/materialModel'
import { IconButton, Popover } from './index'
import { cancelAmberBookmark, pulseAmberBookmark } from './motion'
import s from './readingChrome.module.css'

// The editor also mounts a hidden Markdown preview. Only target the live pane.
const bodySelector = '[data-material-prose-body="true"], .toastui-editor-ww-container .toastui-editor-contents'
const headings = 'h1, h2, h3, h4'

export function scrollToOutlineEntry(
  root: HTMLElement | null,
  entry: OutlineEntry,
  totalLength: number,
  behavior: ScrollBehavior = 'smooth',
) {
  if (!root) return
  const body = root.querySelector<HTMLElement>(bodySelector)
  let target: HTMLElement | undefined
  if (body && entry.headingIndex !== null) {
    target = body.querySelectorAll<HTMLElement>(headings)[entry.headingIndex]
  } else if (body) {
    const normalize = (value: string) => value.toLowerCase().replace(/[^\p{L}\p{N}]/gu, '')
    const expected = normalize(entry.text)
    target = Array.from(body.querySelectorAll<HTMLElement>('p, li, h1, h2, h3, h4'))
      .find(el => normalize(el.textContent ?? '').startsWith(expected))
  }
  const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
  if (reduced) behavior = 'instant'
  if (target) {
    // Scroll only the reading surface. The editor has nested overflow wrappers
    // that otherwise clip the first heading's scroll margin under the toolbar.
    const margin = Number.parseFloat(getComputedStyle(target).scrollMarginTop) || 0
    const top = root.scrollTop + target.getBoundingClientRect().top - root.getBoundingClientRect().top - margin
    if (Math.abs(top - root.scrollTop) > 3 * root.clientHeight) behavior = 'instant'
    if (root.scrollTo) root.scrollTo({ top, behavior })
    else target.scrollIntoView?.({ block: 'start', behavior })
    pulseAmberBookmark(target, behavior === 'instant' ? 40 : 180)
    return top
  } else if (totalLength > 0) {
    const top = (entry.offset / totalLength) * root.scrollHeight
    if (root.scrollTo) root.scrollTo({ top, behavior })
    else root.scrollTop = top
    return top
  }
}

export function useOutlineScrollSpy({
  items,
  scrollRoot,
  offsetPx = 96,
}: {
  items: OutlineEntry[]
  scrollRoot: RefObject<HTMLDivElement | null>
  offsetPx?: number
}) {
  const [active, setActive] = useState(0)
  const [progressPct, setProgressPct] = useState(0)
  const jump = useRef<{ entry: OutlineEntry; top: number; remaining: number } | null>(null)

  const jumpTo = useCallback((entry: OutlineEntry, totalLength: number) => {
    const root = scrollRoot.current
    const index = items.indexOf(entry)
    if (!root || index < 0) return
    const requested = scrollToOutlineEntry(root, entry, totalLength)
    if (requested === undefined) return
    const top = Math.max(0, Math.min(requested, root.scrollHeight - root.clientHeight))
    jump.current = { entry, top, remaining: Math.abs(root.scrollTop - top) }
    setActive(index)
  }, [items, scrollRoot])

  const headingToOutlineIndex = useMemo(() => {
    const map = new Map<number, number>()
    items.forEach((item, idx) => {
      if (item.headingIndex !== null) map.set(item.headingIndex, idx)
    })
    return map
  }, [items])

  useEffect(() => {
    const root = scrollRoot.current
    if (!root) return
    let raf = 0
    let settleTimer = 0
    const sync = (settled = false) => {
      raf = 0
      window.clearTimeout(settleTimer)
      const maxScroll = Math.max(0, root.scrollHeight - root.clientHeight)
      const pct = maxScroll > 0 ? Math.min(100, Math.max(0, Math.round((root.scrollTop / maxScroll) * 100))) : 0
      setProgressPct(prev => (prev === pct ? prev : pct))

      // Several short sections can share the same clamped scroll destination.
      // Keep the chosen one through the animation and until the reader moves.
      const target = jump.current
      if (target && items.includes(target.entry)) {
        const remaining = Math.abs(root.scrollTop - target.top)
        if (remaining <= 1) {
          target.remaining = 0
          return
        }
        if (remaining <= target.remaining && !settled) {
          target.remaining = remaining
          // A wheel or touch gesture can interrupt native smooth scrolling.
          settleTimer = window.setTimeout(() => {
            if (jump.current === target && !raf) sync(true)
          }, 120)
          return
        }
      }
      jump.current = null
      if (items.length === 0) return
      const hs = root.querySelector(bodySelector)?.querySelectorAll<HTMLElement>(headings)
      if (!hs?.length) return
      if (maxScroll > 0 && root.scrollTop >= maxScroll - 1) {
        const last = headingToOutlineIndex.get(hs.length - 1)
        if (last !== undefined) setActive(last)
        return
      }
      let currentHeading = -1
      const top = root.getBoundingClientRect().top + offsetPx
      hs.forEach((h, i) => {
        if (h.getBoundingClientRect().top <= top) currentHeading = i
      })
      if (currentHeading >= 0) {
        const mapped = headingToOutlineIndex.get(currentHeading)
        if (mapped !== undefined) setActive(prev => (prev === mapped ? prev : mapped))
      } else {
        setActive(prev => (prev === 0 ? prev : 0))
      }
    }
    const onScroll = () => {
      if (raf) return
      raf = window.requestAnimationFrame(() => sync())
    }
    const onManualScroll = () => {
      cancelAmberBookmark()
    }
    root.addEventListener('scroll', onScroll, { passive: true })
    root.addEventListener('wheel', onManualScroll, { passive: true })
    root.addEventListener('touchstart', onManualScroll, { passive: true })
    sync()
    return () => {
      root.removeEventListener('scroll', onScroll)
      root.removeEventListener('wheel', onManualScroll)
      root.removeEventListener('touchstart', onManualScroll)
      if (raf) window.cancelAnimationFrame(raf)
      window.clearTimeout(settleTimer)
    }
  }, [scrollRoot, items, headingToOutlineIndex, offsetPx])

  return { active, jumpTo, progressPct }
}

export function useNoteOutline(content: string, scrollRoot: RefObject<HTMLDivElement | null>) {
  const items = useMemo(() => outlineOf(content), [content])
  const { active, jumpTo, progressPct } = useOutlineScrollSpy({ items, scrollRoot })
  return {
    items, active, progressPct,
    onSelect(entry: OutlineEntry) {
      jumpTo(entry, content.length)
    },
  }
}

function OutlineEntriesList({
  items,
  active,
  onSelect,
}: {
  items: OutlineEntry[]
  active: number
  onSelect: (index: number) => void
}) {
  const minLevel = useMemo(() => (items.length ? Math.min(...items.map(i => i.level)) : 1), [items])
  const listRef = useRef<HTMLOListElement | null>(null)
  const [browseIndex, setBrowseIndex] = useState<number | null>(null)
  const tabStop = browseIndex !== null && items[browseIndex] ? browseIndex : items[active] ? active : 0

  useLayoutEffect(() => {
    // scrollIntoView on a sticky rail also scrolls its ancestors, cancelling
    // the reader's in-flight jump. Keep automatic tracking inside the list.
    const list = listRef.current
    if (!list) return
    const reveal = () => {
      const row = list.children[tabStop]
      if (!row || !list.clientHeight || list.scrollHeight <= list.clientHeight) return
      const viewport = list.getBoundingClientRect()
      const item = row.getBoundingClientRect()
      const gutter = Math.min(item.height, Math.max(0, (viewport.height - item.height) / 2))
      if (item.top < viewport.top || item.height > viewport.height) list.scrollTop += item.top - viewport.top - gutter
      else if (item.bottom > viewport.bottom) list.scrollTop += item.bottom - viewport.bottom + gutter
    }
    reveal()
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(reveal)
    observer.observe(list)
    return () => observer.disconnect()
  }, [tabStop])

  return (
    <ol
      ref={listRef}
      className={s.outlineList}
      onBlur={event => {
        if (!event.currentTarget.contains(event.relatedTarget)) setBrowseIndex(null)
      }}
    >
      {items.map((it, i) => {
        const depth = Math.max(0, it.level - minLevel)
        const isActive = i === active
        return (
          <li key={`${it.line}-${i}`}>
            <button
              type="button"
              title={it.text}
              tabIndex={i === tabStop ? 0 : -1}
              className={s.outlineItem}
              data-depth={depth}
              data-active={isActive || undefined}
              aria-current={isActive ? 'location' : undefined}
              style={{ '--indent': depth } as CSSProperties}
              onKeyDown={event => {
                if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return
                let next = i
                if (event.key === 'ArrowUp') next = Math.max(0, i - 1)
                else if (event.key === 'ArrowDown') next = Math.min(items.length - 1, i + 1)
                else if (event.key === 'Home') next = 0
                else if (event.key === 'End') next = items.length - 1
                else return
                event.preventDefault()
                setBrowseIndex(next)
                listRef.current?.children[next]?.querySelector('button')?.focus({ preventScroll: true })
              }}
              onClick={() => {
                setBrowseIndex(null)
                onSelect(i)
              }}
            >
              <span>{it.text}</span>
            </button>
          </li>
        )
      })}
    </ol>
  )
}

export function DocumentOutlineRail({
  items,
  active,
  progressPct,
  onSelect,
  footerCard,
  className,
}: {
  items: OutlineEntry[]
  active: number
  progressPct?: number
  onSelect: (entry: OutlineEntry, index: number) => void
  footerCard?: ReactNode
  className?: string
}) {
  return (
    <aside className={className ? `${s.outlineRail} ${className}` : s.outlineRail} aria-label="目录">
      <nav className={s.outlineCard} aria-label="文档目录">
        <div className={s.outlineHead}>
          <p className={s.outlineTitle}>
            <ListTree strokeWidth={1.6} aria-hidden />
            <span>目录</span>
          </p>
          {typeof progressPct === 'number' && (
            <span className={s.outlinePct}>{progressPct}%</span>
          )}
        </div>
        <OutlineEntriesList
          items={items}
          active={active}
          onSelect={idx => {
            const entry = items[idx]
            if (entry) onSelect(entry, idx)
          }}
        />
      </nav>
      {footerCard}
    </aside>
  )
}

export function CompactOutlinePopover({
  items,
  active,
  progressPct,
  onSelect,
  className,
}: {
  items: OutlineEntry[]
  active: number
  progressPct?: number
  onSelect: (entry: OutlineEntry, index: number) => void
  className?: string
}) {
  const [open, setOpen] = useState(false)
  if (items.length < 2) return null

  return (
    <Popover
      open={open}
      onOpenChange={setOpen}
      align="end"
      width={284}
      trigger={
        <IconButton
          label="文档目录"
          title="文档目录"
          size="sm"
          className={className}
          noTooltip
        >
          <ListTree strokeWidth={1.5} />
        </IconButton>
      }
    >
      <div className={s.compactOutlineBody}>
        <div className={s.outlineHead}>
          <p className={s.outlineTitle}>
            <ListTree strokeWidth={1.6} aria-hidden />
            <span>目录</span>
          </p>
          {typeof progressPct === 'number' && (
            <span className={s.outlinePct}>{progressPct}%</span>
          )}
        </div>
        <OutlineEntriesList
          items={items}
          active={active}
          onSelect={idx => {
            const entry = items[idx]
            if (entry) {
              onSelect(entry, idx)
              setOpen(false)
            }
          }}
        />
      </div>
    </Popover>
  )
}
