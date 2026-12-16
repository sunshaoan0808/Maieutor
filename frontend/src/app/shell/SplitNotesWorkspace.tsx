import { lazy, Suspense, useEffect, useRef, useState, type PointerEvent, type ReactNode } from 'react'
import { useNavigate } from 'react-router-dom'
import { useSplitNoteDraft } from '../../features/notes/useSplitNoteDraft'
import { OPEN_SPLIT_NOTE_EVENT } from '../../features/notes/splitNoteEvents'
import { COACH_NOTE_INSERT_EVENT, type ChatDraggableBlock } from '../../lib/chatBlockDrag'
import { useChrome, useRightRailObstruction, useShell } from './shellStore'
import s from './shell.module.css'

const SplitNotesPanel = lazy(() => import('../../features/notes/SplitNotesPanel').then(m => ({ default: m.SplitNotesPanel })))

function readPreference(key: string) {
  try { return localStorage.getItem(key) } catch { return null }
}

function rememberPreference(key: string, value: string) {
  try { localStorage.setItem(key, value) } catch { /* The current session still retains the layout. */ }
}

export function SplitNotesWorkspace({ children }: { children: ReactNode }) {
  const navigate = useNavigate()
  const open = useShell(st => st.splitNotesOpen)
  const setOpen = useShell(st => st.setSplitNotesOpen)
  const title = useChrome(st => st.title)
  const draft = useSplitNoteDraft()
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [pending, setPending] = useState<ChatDraggableBlock[]>([])
  const [side, setSide] = useState<'left' | 'right'>(() => readPreference('mx_chat_notes_side') === 'left' ? 'left' : 'right')
  const [width, setWidth] = useState(() => {
    const saved = Number(readPreference('mx_chat_notes_width_pct'))
    return saved >= 28 && saved <= 62 ? saved : 44
  })
  const workspace = useRef<HTMLDivElement>(null)
  useRightRailObstruction(open)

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

  const startResize = (e: PointerEvent<HTMLDivElement>) => {
    const host = workspace.current
    if (!host || !host.clientWidth) return
    e.preventDefault()
    const handle = e.currentTarget
    const start = e.clientX
    let next = width
    handle.setPointerCapture(e.pointerId)
    handle.onpointermove = event => {
      const delta = (side === 'left' ? 1 : -1) * (event.clientX - start)
      next = Math.max(28, Math.min(62, width + delta / host.clientWidth * 100))
      host.style.setProperty('--mx-notes-width', `${next}%`)
    }
    handle.onlostpointercapture = () => {
      handle.onpointermove = handle.onlostpointercapture = null
      setWidth(next)
      rememberPreference('mx_chat_notes_width_pct', String(next))
    }
  }

  return (
    <div ref={workspace} className={s.workspace} data-notes-split={open ? side : undefined}
      style={{ '--mx-notes-width': `${width}%` } as React.CSSProperties}>
      {children}
      {open && (
        <div className={s.notesPane}>
          <Suspense fallback={null}>
            <SplitNotesPanel
              side={side}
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
            />
          </Suspense>
        </div>
      )}
    </div>
  )
}
