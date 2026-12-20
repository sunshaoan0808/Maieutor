import { useEffect, useRef, useState, type PointerEvent } from 'react'
import { tr } from '../../i18n'
import { Kbd } from '../../ui'
import { prefersReducedMotion } from '../../ui/motion'
import { Prose } from '../../ui/Prose'
import s from './recall.module.css'

/*
 * Shared active-recall UI. The same four grades drive 复习 and 错题本, so the
 * learner meets one vocabulary for "how well did I remember this".
 * Quality values follow the backend's 0–5 scale (SM-2 / FSRS input).
 */

export interface RecallGrade {
  key: 'again' | 'hard' | 'good' | 'easy'
  quality: number
  label: string
  body: string
  hotkey: string
}

export const RECALL_GRADES: readonly RecallGrade[] = [
  { key: 'again', quality: 1, label: '没想起来', body: '还要再练', hotkey: '1' },
  { key: 'hard', quality: 3, label: '勉强', body: '想了很久', hotkey: '2' },
  { key: 'good', quality: 4, label: '想起来了', body: '记得要点', hotkey: '3' },
  { key: 'easy', quality: 5, label: '很轻松', body: '马上想起', hotkey: '4' },
]

/** Freeze the first reveal, including an empty answer for mental recall. */
export function useRecallAnswer() {
  const [attempt, setAttempt] = useState('')
  const [answer, setAnswer] = useState<string | null>(null)
  const reveal = () => setAnswer(first => first ?? (attempt.trim() ? attempt : ''))
  const reset = () => { setAnswer(null); setAttempt('') }
  return { attempt, setAttempt, answer, reveal, reset }
}

/** Grade bound to a number key, if any. */
export function gradeForKey(key: string): RecallGrade | undefined {
  return RECALL_GRADES.find(g => g.hotkey === key)
}

/** Recall difficulty tag the wrong-question book stores next to a grade. */
export function recallDifficulty(quality: number): 'easy' | 'hard' | 'forgot' {
  if (quality >= 5) return 'easy'
  if (quality >= 3) return 'hard'
  return 'forgot'
}

/**
 * Elastic horizontal swipe gesture for active-recall cards.
 * - Desktop mouse inside prose/math/headings or active text selection never hijacks selection.
 * - Live pointermove writes CSS custom properties directly on the card DOM (zero React re-renders).
 * - Linear 0.68 tracking up to `threshold` (104px), then 0.24 rubber damping for clear detent feel.
 * - Committing past threshold holds the card gently in-flight (`±44px`) until submit completes or rolls back.
 */
export function useRecallCardSwipe({
  enabled,
  busy = false,
  onSwipeLeft,
  onSwipeRight,
  threshold = 104,
  leftLabel = tr('没想起来 · 1 档'),
  rightLabel = tr('想起来了 · 3 档'),
}: {
  enabled: boolean
  busy?: boolean
  onSwipeLeft: () => void
  onSwipeRight: () => void
  threshold?: number
  leftLabel?: string
  rightLabel?: string
}) {
  const startRef = useRef<{ id: number; x: number; y: number; active: boolean; rawDx: number } | null>(null)
  const elRef = useRef<HTMLElement | null>(null)
  const snapTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const commitFallbackTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const prevBusyRef = useRef(busy)

  const [phase, setPhase] = useState<{
    dragging: boolean
    snapping: boolean
    dir: 'left' | 'right' | null
    committed: boolean
    committing: 'left' | 'right' | null
  }>({
    dragging: false,
    snapping: false,
    dir: null,
    committed: false,
    committing: null,
  })

  const writeVars = (el: HTMLElement | null, x: number, rot: number, progress: number) => {
    if (!el) return
    el.style.setProperty('--swipe-x', `${x.toFixed(1)}px`)
    el.style.setProperty('--swipe-rot', `${rot.toFixed(2)}deg`)
    el.style.setProperty('--swipe-progress', progress.toFixed(3))
  }

  const clearVars = (el: HTMLElement | null) => {
    if (!el) return
    el.style.removeProperty('--swipe-x')
    el.style.removeProperty('--swipe-rot')
    el.style.removeProperty('--swipe-progress')
  }

  const snapBack = () => {
    if (snapTimer.current) clearTimeout(snapTimer.current)
    if (commitFallbackTimer.current) clearTimeout(commitFallbackTimer.current)
    writeVars(elRef.current, 0, 0, 0)
    setPhase({ dragging: false, snapping: true, dir: null, committed: false, committing: null })
    snapTimer.current = setTimeout(() => {
      clearVars(elRef.current)
      setPhase(prev => (prev.snapping ? { ...prev, snapping: false } : prev))
    }, 340)
  }

  useEffect(() => {
    const wasBusy = prevBusyRef.current
    prevBusyRef.current = busy
    // When an in-flight swipe commit resolves (or fails) while still mounted, ease back to rest.
    if (wasBusy && !busy && phase.committing) {
      snapBack()
    }
  }, [busy, phase.committing])

  useEffect(() => {
    if (!enabled && !phase.committing) {
      startRef.current = null
      clearVars(elRef.current)
      setPhase(prev => (prev.dragging || prev.snapping ? { dragging: false, snapping: false, dir: null, committed: false, committing: null } : prev))
    } else if (enabled && phase.committing && !busy) {
      snapBack()
    }
  }, [enabled, busy, phase.committing])

  useEffect(() => {
    if (!phase.dragging) return
    const abort = () => {
      const start = startRef.current
      const el = elRef.current
      startRef.current = null
      if (start && el && typeof el.hasPointerCapture === 'function' && el.hasPointerCapture(start.id)) {
        el.releasePointerCapture(start.id)
      }
      snapBack()
    }
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault()
        e.stopPropagation()
        abort()
      }
    }
    window.addEventListener('blur', abort)
    window.addEventListener('keydown', onKeyDown, true)
    return () => {
      window.removeEventListener('blur', abort)
      window.removeEventListener('keydown', onKeyDown, true)
    }
  }, [phase.dragging])

  useEffect(() => () => {
    if (snapTimer.current) clearTimeout(snapTimer.current)
    if (commitFallbackTimer.current) clearTimeout(commitFallbackTimer.current)
  }, [])

  const isInteractive = (target: EventTarget | null) => {
    if (!(target instanceof Element)) return false
    return Boolean(
      target.closest('input, textarea, button, a, select, label, [contenteditable="true"], pre, code, [role="button"], [role="option"], [role="tab"]'),
    )
  }

  const isSelectableProse = (target: EventTarget | null) => {
    if (!(target instanceof Element)) return false
    return Boolean(
      target.closest('p, h1, h2, h3, h4, li, blockquote, table, td, th, .katex, .katex-display, [data-selectable-prose]'),
    )
  }

  const release = (el: HTMLElement, pointerId: number, commit: boolean, rawDx: number) => {
    startRef.current = null
    if (typeof el.hasPointerCapture === 'function' && el.hasPointerCapture(pointerId)) {
      el.releasePointerCapture(pointerId)
    }
    if (commit && Math.abs(rawDx) >= threshold) {
      const dir: 'left' | 'right' = rawDx > 0 ? 'right' : 'left'
      if (prefersReducedMotion()) {
        clearVars(el)
        setPhase({ dragging: false, snapping: false, dir: null, committed: false, committing: null })
      } else {
        const holdX = dir === 'right' ? 44 : -44
        const holdRot = dir === 'right' ? 1.6 : -1.6
        writeVars(el, holdX, holdRot, 1)
        setPhase({ dragging: false, snapping: false, dir, committed: true, committing: dir })
        if (commitFallbackTimer.current) clearTimeout(commitFallbackTimer.current)
        commitFallbackTimer.current = setTimeout(() => {
          if (!prevBusyRef.current) snapBack()
        }, 280)
      }
      if (dir === 'right') onSwipeRight()
      else onSwipeLeft()
      return
    }
    if (Math.abs(rawDx) > 0) {
      snapBack()
    } else {
      clearVars(el)
      setPhase({ dragging: false, snapping: false, dir: null, committed: false, committing: null })
    }
  }

  const onPointerDown = (e: PointerEvent<HTMLElement>) => {
    if (!enabled) return
    if (e.pointerType === 'mouse') {
      if (e.button !== 0) return
      if (isSelectableProse(e.target)) return
      const sel = typeof window !== 'undefined' && typeof window.getSelection === 'function' ? window.getSelection() : null
      if (sel && !sel.isCollapsed) return
    }
    if (isInteractive(e.target)) return
    if (snapTimer.current) clearTimeout(snapTimer.current)
    elRef.current = e.currentTarget
    startRef.current = { id: e.pointerId, x: e.clientX, y: e.clientY, active: false, rawDx: 0 }
  }

  const onPointerMove = (e: PointerEvent<HTMLElement>) => {
    const start = startRef.current
    if (!start || start.id !== e.pointerId || !enabled) return
    const rawDx = e.clientX - start.x
    const rawDy = e.clientY - start.y
    if (!start.active) {
      if (Math.abs(rawDx) < 12) return
      if (Math.abs(rawDx) <= Math.abs(rawDy) * 1.35) {
        startRef.current = null
        return
      }
      start.active = true
      elRef.current = e.currentTarget
      if (typeof e.currentTarget.setPointerCapture === 'function') {
        e.currentTarget.setPointerCapture(e.pointerId)
      }
    }
    start.rawDx = rawDx
    const abs = Math.abs(rawDx)
    const sign = rawDx >= 0 ? 1 : -1
    const detentVisual = threshold * 0.68
    const visualMag = abs <= threshold
      ? abs * 0.68
      : detentVisual + Math.min(48, (abs - threshold) * 0.24)
    const visualDx = sign * visualMag
    const progress = Math.min(1, abs / threshold)
    const rot = Math.max(-4.5, Math.min(4.5, visualDx * 0.036))

    writeVars(e.currentTarget, visualDx, rot, progress)

    const nextDir: 'left' | 'right' = rawDx > 0 ? 'right' : 'left'
    const nextCommitted = abs >= threshold
    setPhase(prev => (
      prev.dragging && prev.dir === nextDir && prev.committed === nextCommitted && !prev.snapping && prev.committing === null
        ? prev
        : { dragging: true, snapping: false, dir: nextDir, committed: nextCommitted, committing: null }
    ))
  }

  const onPointerUp = (e: PointerEvent<HTMLElement>) => {
    const start = startRef.current
    if (!start || start.id !== e.pointerId) return
    const rawDx = start.active ? e.clientX - start.x : 0
    release(e.currentTarget, e.pointerId, start.active, rawDx)
  }

  const onPointerCancel = (e: PointerEvent<HTMLElement>) => {
    const start = startRef.current
    if (!start || start.id !== e.pointerId) return
    release(e.currentTarget, e.pointerId, false, start.rawDx)
  }

  const activeDir = phase.committing ?? (phase.dragging ? phase.dir : null)
  const previewKey: RecallGrade['key'] | null = activeDir === 'right' ? 'good' : activeDir === 'left' ? 'again' : null
  const stampLabel = activeDir === 'right' ? rightLabel : activeDir === 'left' ? leftLabel : undefined

  const cardProps = {
    'data-swipeable': enabled || undefined,
    'data-dragging': phase.dragging || undefined,
    'data-snapping': phase.snapping || undefined,
    'data-committing': phase.committing || undefined,
    'data-swipe-dir': activeDir || undefined,
    'data-swipe-commit': (phase.dragging && phase.committed) || Boolean(phase.committing) ? true : undefined,
    'data-swipe-label': stampLabel,
    onPointerDown,
    onPointerMove,
    onPointerUp,
    onPointerCancel,
  }

  return { cardProps, previewKey, dir: activeDir, committed: phase.committed || Boolean(phase.committing) }
}

export function RecallGrades({
  onGrade,
  disabled,
  grades = RECALL_GRADES,
  previewKey = null,
  className,
  label = tr('自评：这次想起来了吗'),
}: {
  onGrade: (quality: number) => void
  disabled?: boolean
  grades?: readonly RecallGrade[]
  previewKey?: RecallGrade['key'] | null
  className?: string
  label?: string
}) {
  const drag = useRef<number | null>(null)
  const suppressClick = useRef(false)
  const [dragging, setDragging] = useState(false)
  const [picked, setPicked] = useState<number | null>(null)
  const locate = (e: PointerEvent<HTMLDivElement>) => {
    const hit = document.elementFromPoint(e.clientX, e.clientY)?.closest<HTMLButtonElement>('button[data-g]')
    if (!hit || !e.currentTarget.contains(hit) || hit.disabled) return null
    const rect = hit.getBoundingClientRect()
    hit.style.setProperty('--glow-x', `${e.clientX - rect.left}px`)
    hit.style.setProperty('--glow-y', `${e.clientY - rect.top}px`)
    return grades.find(g => g.key === hit.dataset.g)?.quality ?? null
  }
  const reset = () => {
    drag.current = null
    setDragging(false)
    setPicked(null)
  }

  useEffect(() => {
    if (!dragging) return
    const onEscape = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault()
        e.stopPropagation()
        reset()
      }
    }
    window.addEventListener('blur', reset)
    window.addEventListener('keydown', onEscape, true)
    return () => {
      window.removeEventListener('blur', reset)
      window.removeEventListener('keydown', onEscape, true)
    }
  }, [dragging])

  return (
    <div
      className={className ? `${s.grades} ${className}` : s.grades}
      role="group"
      aria-label={label}
      data-dragging={dragging || undefined}
      onPointerDown={e => {
        if (e.button !== 0 || disabled || drag.current !== null) return
        suppressClick.current = false
        if (e.pointerType !== 'mouse') return
        const hit = (e.target as Element).closest('button')
        if (!hit) return
        if (typeof hit.setPointerCapture === 'function') hit.setPointerCapture(e.pointerId)
        drag.current = e.pointerId
        suppressClick.current = true
        setDragging(true)
        setPicked(locate(e))
      }}
      onPointerMove={e => {
        if (e.pointerType !== 'mouse' || disabled) return
        const quality = locate(e)
        if (drag.current === e.pointerId) setPicked(quality)
      }}
      onPointerUp={e => {
        if (drag.current !== e.pointerId) return
        const quality = locate(e)
        reset()
        if (quality !== null && !disabled) onGrade(quality)
      }}
      onLostPointerCapture={reset}
      onKeyDown={e => {
        if (e.key === 'Escape' && drag.current !== null) {
          e.preventDefault()
          reset()
        }
      }}
    >
      {grades.map((g, index) => (
        <button
          key={g.key}
          type="button"
          className={s.grade}
          data-g={g.key}
          disabled={disabled}
          data-picked={picked === g.quality || undefined}
          data-preview={picked === null && previewKey === g.key ? 'true' : undefined}
          aria-keyshortcuts={g.hotkey}
          onClick={e => {
            // A captured mouse release already selected the grade under the cursor.
            if (!e.detail || !suppressClick.current) onGrade(g.quality)
            suppressClick.current = false
          }}
        >
          <span className={s.gradeTop}>
            {g.label}
            <Kbd>{g.hotkey}</Kbd>
          </span>
          <span className={s.gradeBody}>
            {g.body}
            <span className={s.signal} aria-hidden>
              {[0, 1, 2, 3].map(i => <i key={i} data-lit={i <= index || undefined} style={{ height: 4 + i * 3 }} />)}
            </span>
          </span>
        </button>
      ))}
    </div>
  )
}

export function AnswerReveal({
  answer,
  explanation,
  className,
}: {
  answer?: string | null
  explanation?: string | null
  className?: string
}) {
  const hasAnswer = Boolean(answer?.trim())
  const hasExplanation = Boolean(explanation?.trim())
  return (
    <div className={className ? `${s.reveal} ${className}` : s.reveal}>
      <p className={s.answerLabel}>参考答案</p>
      {hasAnswer ? (
        <div className={s.answerProse}>
          <Prose>{answer!}</Prose>
        </div>
      ) : (
        <p className={s.answer} data-empty="true">
          这道题没有记录标准答案。请对照资料或笔记判断自己答得怎么样。
        </p>
      )}
      {hasExplanation && (
        <div className={s.explain}>
          <p className={s.explainLabel}>为什么</p>
          <div className={s.explainProse}>
            <Prose>{explanation!}</Prose>
          </div>
        </div>
      )}
    </div>
  )
}

export const recallStyles = s
