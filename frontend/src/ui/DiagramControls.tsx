import { forwardRef, memo, useCallback, useImperativeHandle, useRef, useState, type PointerEvent } from 'react'
import { Minus, Plus } from 'lucide-react'
import { tr } from '../i18n'
import type { MindmapLayoutMode } from './MindmapCanvas'
import { pinchTransform, useDiagramWheel, zoomAround, type DiagramTransform } from './diagramZoom'
import s from './richVisual.module.css'

export interface MermaidCanvasHandle {
  fitView: () => void
  zoomIn: () => void
  zoomOut: () => void
}

export function MindmapLayoutSwitch({ mode, onChange }: {
  mode: MindmapLayoutMode
  onChange: (mode: MindmapLayoutMode) => void
}) {
  return (
    <div className={s.tabs} role="group" aria-label={tr('思维导图布局')}>
      {(['balanced', 'right'] as const).map(value => (
        <button
          key={value}
          type="button"
          aria-pressed={mode === value}
          className={mode === value ? `${s.tab} ${s.tabActive}` : s.tab}
          onClick={() => onChange(value)}
        >
          {value === 'balanced' ? tr('左右展开') : tr('靠右展开')}
        </button>
      ))}
    </div>
  )
}

const MERMAID_MIN_SCALE = 0.28
const MERMAID_MAX_SCALE = 8
const clampMermaidScale = (v: number) => Math.min(MERMAID_MAX_SCALE, Math.max(MERMAID_MIN_SCALE, v))
const initialView: DiagramTransform = { x: 0, y: 0, scale: 1 }

const MermaidSvg = memo(function MermaidSvg({ svg }: { svg: string }) {
  return <div className={s.mermaidInner} dangerouslySetInnerHTML={{ __html: svg }} />
})

export const MermaidCanvas = forwardRef<MermaidCanvasHandle, { svg: string }>(function MermaidCanvas({ svg }, ref) {
  const viewport = useRef<HTMLDivElement>(null)
  const viewRef = useRef<DiagramTransform>(initialView)
  const [view, setView] = useState<DiagramTransform>(initialView)
  const [dragging, setDragging] = useState(false)
  const activePointersRef = useRef<Map<number, { x: number; y: number }>>(new Map())
  const dragRef = useRef<{ pointerId: number; lastX: number; lastY: number } | null>(null)

  const applyView = useCallback((next: DiagramTransform) => {
    const cur = viewRef.current
    if (cur.x === next.x && cur.y === next.y && Math.abs(cur.scale - next.scale) < 1e-4) return
    viewRef.current = next
    setView(next)
  }, [])

  const fitView = useCallback(() => {
    applyView(initialView)
  }, [applyView])

  const zoom = useCallback(
    (factor: number, x: number, y: number) => {
      const cur = viewRef.current
      applyView(zoomAround(cur, clampMermaidScale(cur.scale * factor), x, y))
    },
    [applyView],
  )

  const zoomByCenter = useCallback(
    (factor: number) => {
      const el = viewport.current
      const cx = (el?.clientWidth || 720) / 2
      const cy = (el?.clientHeight || 360) / 2
      zoom(factor, cx, cy)
    },
    [zoom],
  )

  const zoomIn = useCallback(() => zoomByCenter(1.22), [zoomByCenter])
  const zoomOut = useCallback(() => zoomByCenter(1 / 1.22), [zoomByCenter])

  useImperativeHandle(ref, () => ({ fitView, zoomIn, zoomOut }), [fitView, zoomIn, zoomOut])
  useDiagramWheel(viewport, zoom)

  const capturePointerSafe = (el: HTMLDivElement, pointerId: number) => {
    try {
      if (typeof el.hasPointerCapture === 'function' && el.hasPointerCapture(pointerId)) return
      if (typeof el.setPointerCapture === 'function') el.setPointerCapture(pointerId)
    } catch {
      // Ignore synthetic/unsupported capture contexts
    }
  }

  const releasePointerSafe = (el: HTMLDivElement, pointerId: number) => {
    try {
      if (typeof el.hasPointerCapture === 'function' && el.hasPointerCapture(pointerId)) {
        el.releasePointerCapture(pointerId)
      }
    } catch {
      // Ignore synthetic/unsupported capture contexts
    }
  }

  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if ((e.target as Element | null)?.closest('a, [data-mm-interactive="true"]')) return
    if (e.pointerType !== 'touch' && e.button !== 0 && e.button !== 1) return
    if (e.button === 1) e.preventDefault()

    const pointerId = typeof e.pointerId === 'number' ? e.pointerId : 0
    const pointers = activePointersRef.current
    pointers.set(pointerId, { x: e.clientX, y: e.clientY })
    capturePointerSafe(e.currentTarget, pointerId)

    if (pointers.size === 1) {
      dragRef.current = { pointerId, lastX: e.clientX, lastY: e.clientY }
      setDragging(true)
      return
    }

    // Two or more pointers -> enter pinch-zoom mode
    dragRef.current = null
    setDragging(true)
    for (const pid of pointers.keys()) {
      capturePointerSafe(e.currentTarget, pid)
    }
  }

  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    const pointerId = typeof e.pointerId === 'number' ? e.pointerId : 0
    const pointers = activePointersRef.current
    if (!pointers.has(pointerId)) return

    if (pointers.size >= 2) {
      const entries = [...pointers.entries()]
      const [idA, prevA] = entries[0]
      const [idB, prevB] = entries[1]
      const nextPt = { x: e.clientX, y: e.clientY }
      pointers.set(pointerId, nextPt)

      if (pointerId === idA || pointerId === idB) {
        const nextA = pointerId === idA ? nextPt : prevA
        const nextB = pointerId === idB ? nextPt : prevB
        const rect = e.currentTarget.getBoundingClientRect()
        applyView(
          pinchTransform(
            viewRef.current,
            prevA,
            prevB,
            nextA,
            nextB,
            rect,
            MERMAID_MIN_SCALE,
            MERMAID_MAX_SCALE,
          ),
        )
      }
      return
    }

    pointers.set(pointerId, { x: e.clientX, y: e.clientY })
    const d = dragRef.current
    if (!d || d.pointerId !== pointerId) return
    const dx = e.clientX - d.lastX
    const dy = e.clientY - d.lastY
    d.lastX = e.clientX
    d.lastY = e.clientY
    const cur = viewRef.current
    applyView({ ...cur, x: cur.x + dx, y: cur.y + dy })
  }

  const endPointer = (e: PointerEvent<HTMLDivElement>) => {
    const pointerId = typeof e.pointerId === 'number' ? e.pointerId : 0
    const pointers = activePointersRef.current
    const wasTracked = pointers.delete(pointerId)
    if (!wasTracked && (!dragRef.current || dragRef.current.pointerId !== pointerId)) return

    releasePointerSafe(e.currentTarget, pointerId)

    if (pointers.size === 1) {
      const [[remId, remPt]] = [...pointers.entries()]
      dragRef.current = { pointerId: remId, lastX: remPt.x, lastY: remPt.y }
      setDragging(true)
      return
    }

    if (pointers.size === 0) {
      dragRef.current = null
      setDragging(false)
    }
  }

  return (
    <div
      ref={viewport}
      className={s.canvas}
      data-dragging={dragging || undefined}
      aria-label={tr('图表画布')}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={endPointer}
      onPointerCancel={endPointer}
      onLostPointerCapture={endPointer}
    >
      <div style={{ transformOrigin: '0 0', transform: `translate(${view.x}px, ${view.y}px) scale(${view.scale})` }}>
        <MermaidSvg svg={svg} />
      </div>
      <div
        className={s.zoomPill}
        data-mm-interactive="true"
        role="group"
        aria-label={tr('视图控制')}
      >
        <button
          type="button"
          className={s.zoomBtn}
          onClick={zoomOut}
          disabled={view.scale <= MERMAID_MIN_SCALE + 1e-3}
          aria-label={tr('缩小')}
          title={tr('缩小')}
        >
          <Minus size={14} strokeWidth={1.7} aria-hidden />
        </button>
        <span className={s.zoomSep} aria-hidden />
        <button
          type="button"
          className={s.zoomPctBtn}
          onClick={fitView}
          aria-label={tr('适应屏幕')}
          title={tr('点击适应屏幕')}
        >
          {`${Math.round(view.scale * 100)}%`}
        </button>
        <span className={s.zoomSep} aria-hidden />
        <button
          type="button"
          className={s.zoomBtn}
          onClick={zoomIn}
          disabled={view.scale >= MERMAID_MAX_SCALE - 1e-3}
          aria-label={tr('放大')}
          title={tr('放大')}
        >
          <Plus size={14} strokeWidth={1.7} aria-hidden />
        </button>
      </div>
    </div>
  )
})
