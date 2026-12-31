import {
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useRef,
  useState,
  type CSSProperties,
  type PointerEvent,
  type ReactNode,
} from 'react'
import { useNavigate } from 'react-router-dom'
import { useSplitNoteDraft } from '../../features/notes/useSplitNoteDraft'
import { OPEN_SPLIT_NOTE_EVENT } from '../../features/notes/splitNoteEvents'
import { COACH_NOTE_INSERT_EVENT, type ChatDraggableBlock } from '../../lib/chatBlockDrag'
import { skipTimedMotion } from '../../ui/motion'
import { useChrome, useRightRailObstruction, useShell } from './shellStore'
import s from './shell.module.css'
import splitCss from '../../features/notes/splitNotes.module.css'

const SplitNotesPanel = lazy(() =>
  import('../../features/notes/SplitNotesPanel').then(m => ({ default: m.SplitNotesPanel })),
)

const DEFAULT_WIDTH = 44
const MIN_WIDTH = 28
const MAX_WIDTH = 62
const SNAP_POINTS = [44, 50] as const
const SNAP_EPSILON = 1.2
const CLOSE_MS = 200

function readPreference(key: string) {
  try {
    return localStorage.getItem(key)
  } catch {
    return null
  }
}

function rememberPreference(key: string, value: string) {
  try {
    localStorage.setItem(key, value)
  } catch {
    /* The current session still retains the layout. */
  }
}

function snapSplitWidth(rawPct: number): { pct: number; snapped: boolean } {
  const clamped = Math.max(MIN_WIDTH, Math.min(MAX_WIDTH, rawPct))
  for (const target of SNAP_POINTS) {
    if (Math.abs(clamped - target) <= SNAP_EPSILON) {
      return { pct: target, snapped: true }
    }
  }
  return { pct: Math.round(clamped * 2) / 2, snapped: false }
}

export function SplitNotesWorkspace({ children }: { children: ReactNode }) {
  const navigate = useNavigate()
  const open = useShell(st => st.splitNotesOpen)
  const setOpen = useShell(st => st.setSplitNotesOpen)
  const title = useChrome(st => st.title)
  const draft = useSplitNoteDraft()
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [pending, setPending] = useState<ChatDraggableBlock[]>([])
  const [side, setSide] = useState<'left' | 'right'>(() =>
    readPreference('mx_chat_notes_side') === 'left' ? 'left' : 'right',
  )
  const [width, setWidth] = useState(() => {
    const saved = Number(readPreference('mx_chat_notes_width_pct'))
    return saved >= MIN_WIDTH && saved <= MAX_WIDTH ? saved : DEFAULT_WIDTH
  })
  const [resizing, setResizing] = useState(false)
  const [ratioBadge, setRatioBadge] = useState<{ pct: number; snapped: boolean; x: number; y: number } | null>(null)
  const [phase, setPhase] = useState<'closed' | 'opening' | 'open' | 'closing'>(() => (open ? 'open' : 'closed'))
  const workspace = useRef<HTMLDivElement>(null)
  useRightRailObstruction(open)

  // Two-phase mount lifecycle so opening/closing glides at 240ms/200ms without layout snap.
  useEffect(() => {
    const immediate = skipTimedMotion()
    if (open) {
      if (immediate) {
        setPhase('open')
        return
      }
      setPhase(prev => (prev === 'open' ? 'open' : 'opening'))
      const raf1 = requestAnimationFrame(() => {
        setPhase('open')
      })
      return () => cancelAnimationFrame(raf1)
    }
    setPhase(prev => {
      if (prev === 'closed') return 'closed'
      return immediate ? 'closed' : 'closing'
    })
    if (immediate) return
    const timer = window.setTimeout(() => setPhase('closed'), CLOSE_MS)
    return () => window.clearTimeout(timer)
  }, [open])

  useEffect(() => {
    const onInsert = (event: Event) => {
      const { detail } = event as CustomEvent<ChatDraggableBlock>
      if (!detail?.markdown) return
      event.preventDefault()
      setPending(queue => [...queue, detail])
      setOpen(true)
    }
    window.addEventListener(COACH_NOTE_INSERT_EVENT, onInsert)
    const onOpenSplitNote = (event: Event) => {
      const { detail } = event as CustomEvent<{ noteId?: string }>
      if (!detail?.noteId) return
      setSelectedId(detail.noteId)
      setOpen(true)
    }
    window.addEventListener(OPEN_SPLIT_NOTE_EVENT, onOpenSplitNote)
    return () => {
      window.removeEventListener(COACH_NOTE_INSERT_EVENT, onInsert)
      window.removeEventListener(OPEN_SPLIT_NOTE_EVENT, onOpenSplitNote)
    }
  }, [setOpen])

  const resetWidth = useCallback(() => {
    setWidth(DEFAULT_WIDTH)
    workspace.current?.style.setProperty('--mx-notes-width', `${DEFAULT_WIDTH}%`)
    rememberPreference('mx_chat_notes_width_pct', String(DEFAULT_WIDTH))
  }, [])

  const startResize = (e: PointerEvent<HTMLDivElement>) => {
    const host = workspace.current
    if (!host || !host.clientWidth || e.button !== 0) return
    e.preventDefault()
    const handle = e.currentTarget
    const rect = host.getBoundingClientRect()
    const startX = e.clientX
    const startWidth = width
    let next = startWidth
    let canceled = false

    setResizing(true)
    const clampY = (y: number) => Math.max(rect.top + 48, Math.min(rect.bottom - 48, y))
    setRatioBadge({ pct: Math.round(startWidth), snapped: SNAP_POINTS.includes(Math.round(startWidth) as 44 | 50), x: e.clientX, y: clampY(e.clientY) })
    try {
      handle.setPointerCapture(e.pointerId)
    } catch {
      /* ignore synthetic pointer events */
    }

    const cleanup = (commit: boolean) => {
      handle.onpointermove = null
      handle.onpointerup = null
      handle.onpointercancel = null
      handle.onlostpointercapture = null
      window.removeEventListener('keydown', onEsc, true)
      setResizing(false)
      setRatioBadge(null)
      if (commit && !canceled) {
        setWidth(next)
        host.style.setProperty('--mx-notes-width', `${next}%`)
        rememberPreference('mx_chat_notes_width_pct', String(next))
      } else {
        host.style.setProperty('--mx-notes-width', `${startWidth}%`)
      }
    }

    const onEsc = (ev: KeyboardEvent) => {
      if (ev.key !== 'Escape') return
      ev.preventDefault()
      ev.stopPropagation()
      canceled = true
      cleanup(false)
    }
    window.addEventListener('keydown', onEsc, true)

    handle.onpointermove = event => {
      const delta = (side === 'left' ? 1 : -1) * (event.clientX - startX)
      const snapped = snapSplitWidth(startWidth + (delta / host.clientWidth) * 100)
      next = snapped.pct
      host.style.setProperty('--mx-notes-width', `${next}%`)
      const boundaryX = side === 'left' ? rect.left + (rect.width * next) / 100 : rect.right - (rect.width * next) / 100
      setRatioBadge({
        pct: Math.round(next),
        snapped: snapped.snapped,
        x: boundaryX,
        y: clampY(event.clientY),
      })
    }
    handle.onpointerup = () => cleanup(true)
    handle.onpointercancel = () => {
      canceled = true
      cleanup(false)
    }
    handle.onlostpointercapture = () => cleanup(!canceled)
  }

  const mounted = phase !== 'closed'

  return (
    <div
      ref={workspace}
      className={s.workspace}
      data-notes-split={mounted ? side : undefined}
      data-resizing={resizing ? 'true' : undefined}
      style={{ '--mx-notes-width': `${width}%` } as CSSProperties}
    >
      {children}
      {mounted && (
        <div className={s.notesPane} data-phase={phase}>
          <div className={s.notesPaneInner}>
            <Suspense fallback={null}>
              <SplitNotesPanel
                side={side}
                resizing={resizing}
                defaultNoteTitle={typeof title === 'string' ? title : null}
                draft={draft}
                selectedId={selectedId}
                onSelect={setSelectedId}
                pendingBlock={pending[0]}
                onPendingBlockConsumed={() => setPending(queue => queue.slice(1))}
                onToggleSide={() => {
                  const next = side === 'right' ? 'left' : 'right'
                  setSide(next)
                  rememberPreference('mx_chat_notes_side', next)
                }}
                onOpenFullNotes={id => {
                  setOpen(false)
                  navigate(id ? `/notes?noteId=${encodeURIComponent(String(id))}` : '/notes')
                }}
                onClose={() => setOpen(false)}
                onResizeStart={startResize}
                onResizeReset={resetWidth}
              />
            </Suspense>
          </div>
        </div>
      )}
      {ratioBadge && (
        <div
          className={splitCss.resizeRatioPill}
          data-snapped={ratioBadge.snapped || undefined}
          style={{ left: `${ratioBadge.x}px`, top: `${ratioBadge.y}px` }}
          aria-hidden
        >
          {side === 'left' ? `${ratioBadge.pct}% · ${100 - ratioBadge.pct}%` : `${100 - ratioBadge.pct}% · ${ratioBadge.pct}%`}
        </div>
      )}
    </div>
  )
}
