import { useEffect, useRef, useState, type CSSProperties, type PointerEvent, type RefObject } from 'react'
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
  const [position, setPosition] = useState(0)
  const [scrollable, setScrollable] = useState(false)
  const [preview, setPreview] = useState<number | null>(null)
  const [focused, setFocused] = useState(false)
  const drag = useRef<{ id: number; start: number } | null>(null)
  const headings = useRef<{ fraction: number; title: string }[]>([])

  useEffect(() => {
    const root = scrollRoot?.current
    if (!root) return
    const sync = () => {
      const extent = root.scrollHeight - root.clientHeight
      setScrollable(extent > 1)
      setPosition(extent > 1 ? clamp(root.scrollTop / extent) : 0)
    }
    sync()
    root.addEventListener('scroll', sync, { passive: true })
    const observer = typeof ResizeObserver === 'function' ? new ResizeObserver(sync) : null
    observer?.observe(root)
    for (const child of root.children) observer?.observe(child)
    return () => { root.removeEventListener('scroll', sync); observer?.disconnect() }
  }, [scrollRoot])

  if (pdf ? pdf.pages < 2 : !scrollable) return null
  const current = pdf ? (pdf.page - 1) / (pdf.pages - 1) : position
  const fraction = preview ?? current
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
    if (root) root.scrollTo({ top: v * (root.scrollHeight - root.clientHeight), behavior: 'instant' })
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
      role="slider" tabIndex={0} className={s.ruler}
      aria-label={pdf ? tr('翻阅 PDF') : tr('阅读位置')}
      aria-valuemin={pdf ? 1 : 0} aria-valuemax={pdf ? pdf.pages : 100}
      aria-valuenow={pdf ? pdf.page : Math.round(current * 100)} aria-valuetext={describe(current)}
      data-open={preview !== null || focused || undefined}
      data-dragging={!!drag.current || undefined}
      style={{ '--progress': `${current * 100}%`, '--at': `${fraction * 100}%` } as CSSProperties}
      onPointerEnter={e => { if (!drag.current) { measure(); setPreview(read(e)) } }}
      onPointerLeave={() => { if (!drag.current) setPreview(null) }}
      onPointerDown={e => {
        if (e.button !== 0 || drag.current) return
        e.preventDefault()
        e.currentTarget.focus({ preventScroll: true })
        e.currentTarget.setPointerCapture(e.pointerId)
        drag.current = { id: e.pointerId, start: current }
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
      onFocus={e => { measure(); setFocused(e.currentTarget.matches(':focus-visible')) }}
      onKeyDown={e => {
        if (e.key === 'Escape') {
          e.preventDefault()
          if (drag.current) e.currentTarget.releasePointerCapture(drag.current.id)
          cancel()
          e.currentTarget.blur()
          return
        }
        const step = pdf ? 1 / (pdf.pages - 1) : 0.01
        const jump = pdf ? step * 10 : 0.1
        const values: Record<string, number> = {
          ArrowRight: current + step, ArrowUp: current + step, ArrowLeft: current - step, ArrowDown: current - step,
          PageUp: current + jump, PageDown: current - jump, Home: 0, End: 1,
        }
        if (typeof values[e.key] === 'number' && !drag.current) {
          e.preventDefault()
          setFocused(true)
          setPreview(null)
          seek(clamp(values[e.key]))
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
