import { Fragment, useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { MessageCircleQuestion, MessageSquareQuote, MessageSquareText, NotebookPen, Search } from 'lucide-react'
import { tr } from '../../i18n'
import s from './coach.module.css'

export interface SelectionTarget {
  text: string
  term: string
  top: number
  left: number
  placement: 'top' | 'bottom'
}

export interface SelectionPopoverAction {
  key: string
  label: string
  tone: 'ink' | 'live' | 'evidence'
  icon: ReactNode
  onSelect: (target: SelectionTarget) => void
}

interface ActionItem {
  key: string
  label: string
  tone: 'ink' | 'live' | 'evidence'
  icon: ReactNode
  onSelect: () => void
}

const EXIT_MS = 160
const VIEWPORT_MARGIN = 8

/**
 * Liquid-Glass floating selection capsule modeled after Apple/Google tactile
 * callout bars: spring-physics reveal from the selection edge, magnetic
 * sliding hover pill, auto-fading adjacent hairline dividers, and smooth exit.
 */
export function SelectionPopover({
  target,
  actions: customActions,
  ariaLabel,
  onAskCoach,
  onComment,
  onSideAsk,
  onSearch,
  onAddToNote,
  onDismiss,
}: {
  target: SelectionTarget | null
  actions?: SelectionPopoverAction[]
  ariaLabel?: string
  onAskCoach?: (term: string, text: string) => void
  onComment?: (term: string, text: string) => void
  onSideAsk?: (term: string, text: string) => void
  onSearch?: (text: string) => void
  onAddToNote?: (text: string) => void
  onDismiss: () => void
}) {
  const [rendered, setRendered] = useState<SelectionTarget | null>(target)
  const [closing, setClosing] = useState(false)
  const [hoveredKey, setHoveredKey] = useState<string | null>(null)
  const [coords, setCoords] = useState<{ top: number; left: number } | null>(null)
  const [pill, setPill] = useState<{ left: number; width: number; visible: boolean; animate: boolean }>({
    left: 0,
    width: 0,
    visible: false,
    animate: false,
  })

  const rootRef = useRef<HTMLDivElement | null>(null)
  const btnRefs = useRef<Map<string, HTMLButtonElement>>(new Map())
  const wasVisibleRef = useRef(false)

  useEffect(() => {
    if (target) {
      setRendered(target)
      setClosing(false)
      return
    }
    if (!rendered) return
    setClosing(true)
    setHoveredKey(null)
    setPill(prev => (prev.visible ? { ...prev, visible: false } : prev))
    wasVisibleRef.current = false
    const timer = window.setTimeout(() => {
      setRendered(null)
      setClosing(false)
    }, EXIT_MS)
    return () => window.clearTimeout(timer)
  }, [target, rendered])

  useEffect(() => {
    if (!target) return
    const onPointerDown = (e: PointerEvent) => {
      const node = e.target as HTMLElement | null
      if (node?.closest('[data-side-pick-popover]')) return
      onDismiss()
    }
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault()
        onDismiss()
      }
    }
    const onScroll = (e: Event) => {
      const node = e.target as HTMLElement | null
      if (node && typeof node.closest === 'function' && node.closest('[data-side-pick-popover]')) return
      onDismiss()
    }
    const onResize = () => {
      onDismiss()
    }
    document.addEventListener('pointerdown', onPointerDown)
    document.addEventListener('keydown', onKeyDown)
    window.addEventListener('scroll', onScroll, true)
    window.addEventListener('resize', onResize)
    return () => {
      document.removeEventListener('pointerdown', onPointerDown)
      document.removeEventListener('keydown', onKeyDown)
      window.removeEventListener('scroll', onScroll, true)
      window.removeEventListener('resize', onResize)
    }
  }, [target, onDismiss])

  const syncHoverPill = useCallback((key: string | null) => {
    if (!key) {
      wasVisibleRef.current = false
      setPill(prev => (prev.visible ? { ...prev, visible: false } : prev))
      return
    }
    const btn = btnRefs.current.get(key)
    if (!btn) return
    const left = btn.offsetLeft
    const width = btn.offsetWidth
    if (width <= 0) return
    const animate = wasVisibleRef.current
    wasVisibleRef.current = true
    setPill({ left, width, visible: true, animate })
  }, [])

  useLayoutEffect(() => {
    syncHoverPill(hoveredKey)
  }, [hoveredKey, syncHoverPill])

  const hasAskCoach = Boolean(onAskCoach)
  const hasComment = Boolean(onComment)
  const hasSideAsk = Boolean(onSideAsk)
  const hasSearch = Boolean(onSearch)
  const hasAddToNote = Boolean(onAddToNote)
  const customActionSignature = customActions ? customActions.map(a => a.key).join('|') : ''

  useLayoutEffect(() => {
    if (!rendered) {
      setCoords(null)
      return
    }
    const el = rootRef.current
    const vw = window.innerWidth
    const vh = window.innerHeight
    const rect = el?.getBoundingClientRect()
    const measuredWidth = rect?.width || el?.offsetWidth || 0
    const measuredHeight = rect?.height || el?.offsetHeight || 44
    const halfWidth = measuredWidth > 0 ? measuredWidth / 2 : 0
    const minLeft = Math.min(vw / 2, halfWidth + VIEWPORT_MARGIN)
    const maxLeft = Math.max(minLeft, vw - halfWidth - VIEWPORT_MARGIN)
    const clampedLeft = Math.round(Math.max(minLeft, Math.min(maxLeft, rendered.left)))
    const maxTop = Math.max(VIEWPORT_MARGIN, vh - measuredHeight - VIEWPORT_MARGIN)
    const clampedTop = Math.round(Math.max(VIEWPORT_MARGIN, Math.min(maxTop, rendered.top)))
    setCoords(prev => (prev && prev.left === clampedLeft && prev.top === clampedTop ? prev : { left: clampedLeft, top: clampedTop }))
  }, [rendered, hasAskCoach, hasComment, hasSideAsk, hasSearch, hasAddToNote, customActionSignature])

  if (!rendered) return null

  const active = rendered
  const finish = () => {
    onDismiss()
    window.getSelection()?.removeAllRanges()
  }

  const actions: ActionItem[] = customActions
    ? customActions.map(item => ({
        key: item.key,
        label: item.label,
        tone: item.tone,
        icon: item.icon,
        onSelect: () => {
          item.onSelect(active)
          finish()
        },
      }))
    : []

  if (!customActions) {
    if (onAskCoach) {
      actions.push({
        key: 'askCoach',
        label: tr('问教练'),
        tone: 'ink',
        icon: <MessageSquareText aria-hidden="true" />,
        onSelect: () => {
          onAskCoach(active.term, active.text)
          finish()
        },
      })
    }
    if (onComment) {
      actions.push({
        key: 'comment',
        label: tr('评论'),
        tone: 'ink',
        icon: <MessageSquareQuote aria-hidden="true" />,
        onSelect: () => {
          onComment(active.term, active.text)
          finish()
        },
      })
    }
    if (onSideAsk) {
      actions.push({
        key: 'sideAsk',
        label: tr('问教练球'),
        tone: 'live',
        icon: <MessageCircleQuestion aria-hidden="true" />,
        onSelect: () => {
          onSideAsk(active.term, active.text)
          finish()
        },
      })
    }
    if (onSearch) {
      actions.push({
        key: 'search',
        label: tr('搜资料'),
        tone: 'ink',
        icon: <Search aria-hidden="true" />,
        onSelect: () => {
          onSearch(active.text)
          finish()
        },
      })
    }
    if (onAddToNote) {
      actions.push({
        key: 'note',
        label: tr('添加到笔记'),
        tone: 'evidence',
        icon: <NotebookPen aria-hidden="true" />,
        onSelect: () => {
          onAddToNote(active.text)
          finish()
        },
      })
    }
  }

  if (actions.length === 0) return null

  const hoveredIndex = hoveredKey ? actions.findIndex(a => a.key === hoveredKey) : -1
  const top = coords?.top ?? active.top
  const left = coords?.left ?? active.left

  const popover = (
    <div
      ref={rootRef}
      className={s.selPopover}
      data-side-pick-popover="true"
      data-placement={active.placement}
      data-state={closing ? 'closing' : 'open'}
      role="toolbar"
      aria-label={ariaLabel ?? tr('划词快捷操作')}
      style={{ top, left }}
      onPointerLeave={() => setHoveredKey(null)}
    >
      <span
        aria-hidden="true"
        className={s.selHoverPill}
        data-visible={pill.visible || undefined}
        data-animate={pill.animate || undefined}
        style={{
          transform: `translate3d(${pill.left}px, 0, 0)`,
          width: `${pill.width}px`,
        }}
      />
      {actions.map((action, index) => {
        const hideDividerAfter = hoveredIndex === index || hoveredIndex === index + 1
        return (
          <Fragment key={action.key}>
            <button
              ref={node => {
                if (node) btnRefs.current.set(action.key, node)
                else btnRefs.current.delete(action.key)
              }}
              type="button"
              className={s.selAction}
              data-tone={action.tone}
              data-hovered={hoveredKey === action.key || undefined}
              style={{ '--sel-idx': index } as React.CSSProperties}
              onMouseDown={e => e.preventDefault()}
              onPointerEnter={() => setHoveredKey(action.key)}
              onFocus={() => setHoveredKey(action.key)}
              onBlur={() => setHoveredKey(prev => (prev === action.key ? null : prev))}
              onClick={action.onSelect}
            >
              <span className={s.selIcon}>{action.icon}</span>
              <span className={s.selLabel}>{action.label}</span>
            </button>
            {index < actions.length - 1 && (
              <i
                aria-hidden="true"
                className={s.selDivider}
                data-hidden={hideDividerAfter || undefined}
              />
            )}
          </Fragment>
        )
      })}
    </div>
  )

  return typeof document !== 'undefined' ? createPortal(popover, document.body) : popover
}
