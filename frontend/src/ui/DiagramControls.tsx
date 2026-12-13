import { forwardRef, memo, useCallback, useImperativeHandle, useRef, useState } from 'react'
import { tr } from '../i18n'
import type { MindmapLayoutMode } from './MindmapCanvas'
import { useDiagramWheel, zoomAround } from './diagramZoom'
import s from './richVisual.module.css'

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

const initialView = { x: 0, y: 0, scale: 1 }
const MermaidSvg = memo(function MermaidSvg({ svg }: { svg: string }) {
  return <div className={s.mermaidInner} dangerouslySetInnerHTML={{ __html: svg }} />
})

export const MermaidCanvas = forwardRef<{ fitView: () => void }, { svg: string }>(function MermaidCanvas({ svg }, ref) {
  const viewport = useRef<HTMLDivElement>(null)
  const [view, setView] = useState(initialView)
  useImperativeHandle(ref, () => ({ fitView: () => setView(initialView) }), [])
  const zoom = useCallback((factor: number, x: number, y: number) => {
    setView(cur => zoomAround(cur, Math.min(8, Math.max(0.28, cur.scale * factor)), x, y))
  }, [])
  useDiagramWheel(viewport, zoom)
  return (
    <div
      ref={viewport}
      className={s.canvas}
      aria-label={tr('图表画布')}
      onPointerDown={e => {
        if (e.button !== 0 || (e.target as Element).closest('a')) return
        e.currentTarget.setPointerCapture(e.pointerId)
      }}
      onPointerMove={e => {
        if (!e.currentTarget.hasPointerCapture(e.pointerId)) return
        const { movementX, movementY } = e
        setView(cur => ({ ...cur, x: cur.x + movementX, y: cur.y + movementY }))
      }}
    >
      <div style={{ transformOrigin: '0 0', transform: `translate(${view.x}px, ${view.y}px) scale(${view.scale})` }}>
        <MermaidSvg svg={svg} />
      </div>
    </div>
  )
})
