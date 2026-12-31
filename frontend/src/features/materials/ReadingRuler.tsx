import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type PointerEvent, type RefObject } from 'react'
import { tr, trf } from '../../i18n'
import s from './readingRuler.module.css'

type RulerProps =
  | { scrollRoot: RefObject<HTMLDivElement | null> }
  | { page: number; pages: number; goTo: (page: number) => void }

const ticks = Array.from({ length: 61 }, (_, i) => i / 60)
const clamp = (v: number) => Math.max(0, Math.min(1, v))

/** Text follows the pointer; PDF pages are expensive, so only render on release. */
export function ReadingRuler(props: RulerProps) {
  const scrollRoot = 'scrollRoot' in props ? props.scrollRoot : null
  const pdf = 'page' in props ? props : null
  const rulerRef = useRef<HTMLDivElement | null>(null)
  const positionRef = useRef(0)
  const [lensPosition, setLensPosition] = useState(0)
  const [scrollable, setScrollable] = useState(false)
  const [preview, setPreview] = useState<number | null>(null)
  const [focused, setFocused] = useState(false)
  const focusedRef = useRef(false)
  const previewRef = useRef<number | null>(null)
  const drag = useRef<{ id: number; start: number } | null>(null)
  const headings = useRef<{ fraction: number; title: string }[]>([])

  focusedRef.current = focused
  previewRef.current = preview

  useEffect(() => {
    const root = scrollRoot?.current
    if (!root) return
    const sync = () => {
      const extent = root.scrollHeight - root.clientHeight
      const canScroll = extent > 1
      const nextPos = canScroll ? clamp(root.scrollTop / extent) : 0
      positionRef.current = nextPos
      setScrollable(prev => (prev === canScroll ? prev : canScroll))
      const el = rulerRef.current
      if (el) {
        const pct = `${nextPos * 100}%`
        el.style.setProperty('--progress', pct)
        if (previewRef.current === null) {
          el.style.setProperty('--at', pct)
        }
        const pctRounded = Math.round(nextPos * 100)
        el.setAttribute('aria-valuenow', String(pctRounded))
        el.setAttribute('aria-valuetext', `${pctRounded}%`)
      }
      if (focusedRef.current && previewRef.current === null) {
        setLensPosition(prev => (Math.abs(prev - nextPos) < 0.001 ? prev : nextPos))
      }
    }
    sync()
    root.addEventListener('scroll', sync, { passive: true })
    const observer = typeof ResizeObserver === 'function' ? new ResizeObserver(sync) : null
    observer?.observe(root)
    for (const child of root.children) observer?.observe(child)
    return () => { root.removeEventListener('scroll', sync); observer?.disconnect() }
  }, [scrollRoot])

  const visible = pdf ? pdf.pages >= 2 : scrollable
  const current = pdf ? (pdf.page - 1) / Math.max(1, pdf.pages - 1) : lensPosition
  const fraction = preview ?? current

  useLayoutEffect(() => {
    const el = rulerRef.current
    if (!el || !visible) return
    const liveProgress = pdf ? (pdf.page - 1) / Math.max(1, pdf.pages - 1) : positionRef.current
    const liveAt = preview ?? liveProgress
    el.style.setProperty('--progress', `${liveProgress * 100}%`)
    el.style.setProperty('--at', `${liveAt * 100}%`)
  }, [visible, pdf, preview, lensPosition])

  if (!visible) return null
  const pageAt = (v: number) => 1 + Math.round(v * ((pdf?.pages ?? 1) - 1))
  const describe = (v: number) => pdf ? trf('第 {0} 页', [pageAt(v)]) : `${Math.round(v * 100)}%`
  const chapter = headings.current.find(h => h.fraction <= fraction)?.title
  const measure = () => {
    const root = scrollRoot?.current
    if (!root) return
    const offset = root.scrollTop - root.getBoundingClientRect().top - 96
    const extent = Math.max(1, root.scrollHeight - root.clientHeight)
    headings.current = Array.from(root.querySelectorAll('h1[id],h2[id],h3[id],h4[id]'), h => ({
      fraction: (h.getBoundingClientRect().top + offset) / extent,
      title: h.textContent?.trim().slice(0, 96) ?? '',
    })).reverse()
  }
  const seek = (v: number) => {
    const root = scrollRoot?.current
    // The reader normally scrolls smoothly for outline jumps. A direct scrub must
    // override that easing, otherwise every movement restarts the previous scroll.
    if (root) {
      root.scrollTo({ top: v * (root.scrollHeight - root.clientHeight), behavior: 'instant' })
      positionRef.current = v
      rulerRef.current?.style.setProperty('--progress', `${v * 100}%`)
    }
    if (pdf) pdf.goTo(pageAt(v))
  }
  const read = (e: PointerEvent<HTMLDivElement>) => {
    const rect = e.currentTarget.getBoundingClientRect()
    return clamp((e.clientX - rect.left) / Math.max(1, rect.width))
  }
  const cancel = () => {
    if (drag.current && !pdf) seek(drag.current.start)
    drag.current = null
    setPreview(null)
  }

  return (
    <div
      ref={rulerRef}
      role="slider" tabIndex={0} className={s.ruler}
      aria-label={pdf ? tr('翻阅 PDF') : tr('阅读位置')}
      aria-valuemin={pdf ? 1 : 0} aria-valuemax={pdf ? pdf.pages : 100}
      aria-valuenow={pdf ? pdf.page : Math.round(positionRef.current * 100)}
      aria-valuetext={describe(pdf ? current : positionRef.current)}
      data-open={preview !== null || focused || undefined}
      data-dragging={!!drag.current || undefined}
      style={{ '--progress': `${(pdf ? current : positionRef.current) * 100}%`, '--at': `${(preview ?? (pdf ? current : positionRef.current)) * 100}%` } as CSSProperties}
      onPointerEnter={e => {
        if (!drag.current) {
          measure()
          setLensPosition(positionRef.current)
          setPreview(read(e))
        }
      }}
      onPointerLeave={() => { if (!drag.current) setPreview(null) }}
      onPointerDown={e => {
        if (e.button !== 0 || drag.current) return
        e.preventDefault()
        e.currentTarget.focus({ preventScroll: true })
        e.currentTarget.setPointerCapture(e.pointerId)
        drag.current = { id: e.pointerId, start: pdf ? current : positionRef.current }
        const next = read(e)
        setPreview(next)
        if (!pdf) seek(next)
      }}
      onPointerMove={e => {
        if (e.buttons && !drag.current) return
        if (drag.current && drag.current.id !== e.pointerId) return
        const next = read(e)
        setPreview(next)
        if (drag.current && !pdf) seek(next)
      }}
      onPointerUp={e => {
        if (drag.current?.id !== e.pointerId) return
        drag.current = null
        seek(read(e))
        setPreview(null)
        setFocused(false)
      }}
      onLostPointerCapture={() => { if (drag.current) cancel() }}
      onBlur={() => { cancel(); setFocused(false) }}
      onFocus={e => {
        measure()
        setLensPosition(positionRef.current)
        setFocused(e.currentTarget.matches(':focus-visible'))
      }}
      onKeyDown={e => {
        if (e.key === 'Escape') {
          e.preventDefault()
          if (drag.current) e.currentTarget.releasePointerCapture(drag.current.id)
          cancel()
          e.currentTarget.blur()
          return
        }
        const activePos = pdf ? current : positionRef.current
        const step = pdf ? 1 / Math.max(1, pdf.pages - 1) : 0.01
        const jump = pdf ? step * 10 : 0.1
        const values: Record<string, number> = {
          ArrowRight: activePos + step, ArrowUp: activePos + step, ArrowLeft: activePos - step, ArrowDown: activePos - step,
          PageUp: activePos + jump, PageDown: activePos - jump, Home: 0, End: 1,
        }
        if (typeof values[e.key] === 'number' && !drag.current) {
          e.preventDefault()
          const target = clamp(values[e.key])
          setFocused(true)
          setPreview(null)
          setLensPosition(target)
          seek(target)
        }
      }}
    >
      <span className={s.line} />
      {(preview !== null || focused) && <div className={s.lens} aria-hidden>
        {ticks.map(t => <i key={t} style={{ height: 3 + 13 * Math.exp(-(((t - fraction) * 24) ** 2)) }} />)}
        <span className={s.marker} />
        <span className={s.bubble} style={{ transform: `translateX(-${fraction * 100}%)` }}>
          {chapter && <span>{chapter}</span>}<b>{describe(fraction)}</b>
        </span>
      </div>}
    </div>
  )
}
