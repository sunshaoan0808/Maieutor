import { useCallback, useEffect, useMemo, useRef, useState, type PointerEvent } from 'react'
import { Check, CircleHelp, ClipboardCheck, Compass, Focus, LockKeyhole, Maximize2, Minus, Plus, RefreshCcw } from 'lucide-react'
import type { RoadmapStage, RoadmapStatus } from '../../services/learningRoadmapApi'
import { connectedMapNodes, layoutRoadmap, pathBetween, MAP_WIDTH } from './roadmapMapModel'
import s from './roadmapMap.module.css'

type Transform = { x: number; y: number; scale: number }
type Pointer = { x: number; y: number }
const MIN_ZOOM = .38
const MAX_ZOOM = 1.75
const icons: Record<RoadmapStatus, typeof Compass> = {
  mastered: Check, needs_validation: ClipboardCheck,
  learning: Compass, not_started: LockKeyhole, needs_diagnosis: CircleHelp,
}
const clampZoom = (scale: number) => Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, scale))

export function RoadmapMap({
  stages, selectedKey, currentKey, onSelect,
}: {
  stages: RoadmapStage[]
  selectedKey: string | null
  currentKey: string | null
  onSelect: (nodeKey: string, stageKey: string) => void
}) {
  const layout = useMemo(() => layoutRoadmap(stages), [stages])
  const byKey = useMemo(() => new Map(layout.points.map(point => [point.key, point])), [layout])
  const related = useMemo(() => connectedMapNodes(layout, selectedKey), [layout, selectedKey])
  const viewport = useRef<HTMLDivElement>(null)
  const pointers = useRef(new Map<number, Pointer>())
  const pinch = useRef<{ distance: number; scale: number } | null>(null)
  const dragLast = useRef<Pointer | null>(null)
  const transformRef = useRef<Transform>({ x: 0, y: 0, scale: 1 })
  const [transform, setTransform] = useState<Transform>(transformRef.current)
  const [dimensions, setDimensions] = useState({ width: 0, height: 590 })
  const initializedKey = useRef<string | null>(null)
  const nodeKey = currentKey && byKey.has(currentKey) ? currentKey : layout.points[0]?.key ?? null
  const activeIndex = layout.points.findIndex(point => point.key === (selectedKey ?? nodeKey))

  const update = useCallback((next: Transform) => {
    transformRef.current = next
    setTransform(next)
  }, [])

  const locate = useCallback((key: string | null, zoom?: number) => {
    const point = key ? byKey.get(key) : undefined
    const element = viewport.current
    if (!point || !element) return
    const width = element.clientWidth
    const height = element.clientHeight
    const scale = zoom ?? transformRef.current.scale
    update({ x: width / 2 - point.x * scale, y: Math.min(height * .46, 280) - point.y * scale, scale })
  }, [byKey, update])

  const fitWidth = useCallback(() => {
    const element = viewport.current
    if (!element) return
    const scale = clampZoom((element.clientWidth - 32) / MAP_WIDTH)
    locate(nodeKey, scale)
  }, [locate, nodeKey])

  useEffect(() => {
    const element = viewport.current
    if (!element) return
    if (typeof ResizeObserver === 'undefined') {
      // Old embedded browsers and jsdom do not implement ResizeObserver.
      setDimensions({ width: element.clientWidth || 720, height: element.clientHeight || 590 })
      return
    }
    const observer = new ResizeObserver(entries => {
      const rect = entries[0]?.contentRect
      if (rect) setDimensions({ width: rect.width, height: rect.height })
    })
    observer.observe(element)
    return () => observer.disconnect()
  }, [])

  useEffect(() => {
    const signature = stages.map(stage => stage.key).join('|') + ':' + layout.points.length
    if (initializedKey.current === signature || !dimensions.width) return
    initializedKey.current = signature
    const scale = clampZoom(Math.min(1.0, (dimensions.width - 30) / 700))
    locate(nodeKey, scale)
  }, [stages, dimensions.width, layout.points.length, nodeKey, locate])

  const zoomAt = (scale: number, x: number, y: number) => {
    const current = transformRef.current
    const nextScale = clampZoom(scale)
    const ratio = nextScale / current.scale
    update({
      x: x - (x - current.x) * ratio,
      y: y - (y - current.y) * ratio,
      scale: nextScale,
    })
  }

  const zoomStep = (amount: number) => {
    const element = viewport.current
    if (!element) return
    zoomAt(transformRef.current.scale * amount, element.clientWidth / 2, element.clientHeight / 2)
  }

  useEffect(() => {
    // React delegates wheel events using passive listeners in some browsers,
    // so register on the viewport itself to reliably prevent page scrolling.
    const element = viewport.current
    if (!element) return
    const onWheel = (event: globalThis.WheelEvent) => {
      event.preventDefault()
      const rect = element.getBoundingClientRect()
      const current = transformRef.current
      const scale = clampZoom(current.scale * (event.deltaY < 0 ? 1.09 : .91))
      const ratio = scale / current.scale
      const x = event.clientX - rect.left
      const y = event.clientY - rect.top
      update({ x: x - (x - current.x) * ratio, y: y - (y - current.y) * ratio, scale })
    }
    element.addEventListener('wheel', onWheel, { passive: false })
    return () => element.removeEventListener('wheel', onWheel)
  }, [update])

  const pointerDown = (event: PointerEvent<HTMLDivElement>) => {
    if ((event.target as HTMLElement).closest('button')) return
    if (event.pointerType === 'mouse' && event.button !== 0) return
    event.currentTarget.setPointerCapture(event.pointerId)
    pointers.current.set(event.pointerId, { x: event.clientX, y: event.clientY })
    if (pointers.current.size === 1) dragLast.current = { x: event.clientX, y: event.clientY }
    if (pointers.current.size === 2) {
      const [a,b] = [...pointers.current.values()]
      pinch.current = { distance: Math.hypot(a.x - b.x, a.y - b.y), scale: transformRef.current.scale }
      dragLast.current = null
    }
  }
  const pointerMove = (event: PointerEvent<HTMLDivElement>) => {
    if (!pointers.current.has(event.pointerId)) return
    pointers.current.set(event.pointerId, { x: event.clientX, y: event.clientY })
    if (pointers.current.size >= 2) {
      const [a,b] = [...pointers.current.values()]
      const distance = Math.hypot(a.x - b.x, a.y - b.y)
      const rect = event.currentTarget.getBoundingClientRect()
      if (pinch.current && pinch.current.distance > 0) {
        zoomAt(pinch.current.scale * distance / pinch.current.distance,
          (a.x + b.x) / 2 - rect.left, (a.y + b.y) / 2 - rect.top)
      }
      return
    }
    if (dragLast.current) {
      const prev = transformRef.current
      update({
        ...prev,
        x: prev.x + event.clientX - dragLast.current.x,
        y: prev.y + event.clientY - dragLast.current.y,
      })
    }
    dragLast.current = { x: event.clientX, y: event.clientY }
  }
  const pointerUp = (event: PointerEvent<HTMLDivElement>) => {
    pointers.current.delete(event.pointerId)
    pinch.current = null
    dragLast.current = pointers.current.size === 1 ? [...pointers.current.values()][0] : null
    if (event.currentTarget.hasPointerCapture(event.pointerId))
      event.currentTarget.releasePointerCapture(event.pointerId)
  }
  const navigateIndex = (offset: number) => {
    if (!layout.points.length) return
    const index = Math.max(0, Math.min(layout.points.length - 1,
      (activeIndex < 0 ? 0 : activeIndex) + offset))
    const selected = layout.points[index]
    onSelect(selected.key, selected.stage.key)
    locate(selected.key)
  }
  const keyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if ((event.target as HTMLElement).closest('button')) return
    if (event.key === 'ArrowDown' || event.key === 'ArrowRight') {
      event.preventDefault()
      navigateIndex(1)
    } else if (event.key === 'ArrowUp' || event.key === 'ArrowLeft') {
      event.preventDefault()
      navigateIndex(-1)
    } else if (event.key === '+' || event.key === '=') {
      zoomStep(1.16)
    } else if (event.key === '-') {
      zoomStep(1 / 1.16)
    } else if (event.key === 'Home') {
      locate(nodeKey)
    }
  }

  if (!layout.points.length) return <div className={s.empty}>还没有知识节点，请先导入或确认一条路线。</div>
  return (
    <section className={s.shell} aria-label="可拖动学习地图">
      <header className={s.toolbar}>
        <div><strong>学习地图</strong><span>拖动探索路径 · 点击圆点查看任务</span></div>
        <div className={s.controls}>
          <button title="上一个节点" aria-label="上一个节点" disabled={activeIndex <= 0} onClick={() => navigateIndex(-1)}>上一个</button>
          <button title="下一个节点" aria-label="下一个节点" disabled={activeIndex >= layout.points.length - 1} onClick={() => navigateIndex(1)}>下一个</button>
          <button title="缩小地图" aria-label="缩小地图" onClick={() => zoomStep(1 / 1.2)}><Minus size={16}/></button>
          <span aria-live="polite" className={s.zoomLabel}>{Math.round(transform.scale * 100)}%</span>
          <button title="放大地图" aria-label="放大地图" onClick={() => zoomStep(1.2)}><Plus size={16}/></button>
          <button title="适应宽度" aria-label="适应宽度" onClick={fitWidth}><Maximize2 size={16}/></button>
          <button title="定位当前节点" aria-label="定位当前节点" onClick={() => locate(nodeKey)}><Focus size={16}/></button>
        </div>
      </header>
      <div ref={viewport} className={s.viewport} role="region" tabIndex={0}
        aria-label="学习路径地图，拖动平移，鼠标滚轮或双指缩放，方向键切换节点"
        onPointerDown={pointerDown} onPointerMove={pointerMove} onPointerUp={pointerUp}
        onPointerCancel={pointerUp} onKeyDown={keyDown}>
        <div className={s.world}
          style={{ width: layout.width, height: layout.height,
            transform: 'translate(' + transform.x + 'px, ' + transform.y + 'px) scale(' + transform.scale + ')' }}>
          {layout.bands.map((band, i) => (
            <div key={band.key} className={s.island}
              data-tone={i % 3}
              style={{ top: band.y, height: band.height }}>
              <span className={s.islandTitle}>第 {i+1} 阶段 · {band.title}</span>
              <span className={s.islandCount}>{band.count} 个知识节点</span>
            </div>
          ))}
          <svg className={s.links} width={layout.width} height={layout.height} viewBox={'0 0 ' + layout.width + ' ' + layout.height} aria-hidden="true">
            <defs>
              <marker id="map-prerequisite-arrow" markerWidth="7" markerHeight="7" refX="5" refY="3" orient="auto">
                <path d="M0 0 L6 3 L0 6" fill="none" stroke="#a98751" strokeWidth="1.2"/>
              </marker>
            </defs>
            {layout.edges.map(edge => {
              const start = byKey.get(edge.from)
              const end = byKey.get(edge.to)
              if (!start || !end) return null
              const highlight = selectedKey && (edge.from === selectedKey || edge.to === selectedKey)
              return <path key={edge.type + ':' + edge.from + ':' + edge.to}
                d={pathBetween(start, end)} className={edge.type === 'sequence' ? s.sequence : s.prerequisite}
                data-highlighted={highlight || undefined}
                markerEnd={edge.type === 'prerequisite' ? 'url(#map-prerequisite-arrow)' : undefined}/>
            })}
          </svg>
          {layout.points.map(point => {
            const node = point.node
            const Icon = icons[node.status] ?? CircleHelp
            const active = selectedKey === node.key
            const relatedNode = related.has(node.key)
            return (
              <button key={node.key} type="button" className={s.node}
                data-status={node.status} data-current={node.key === nodeKey || undefined}
                data-selected={active || undefined} data-related={relatedNode || undefined}
                data-due={node.review_due || undefined} data-blocked={node.blocked || undefined}
                style={{ left: point.x - 90, top: point.y - 40 }}
                aria-pressed={active}
                aria-label={'第 ' + (point.globalIndex+1) + ' 节点，' + node.title + '，' + node.status_label + (node.review_due ? '，需要复习' : '')}
                onClick={() => onSelect(node.key, point.stage.key)}>
                <span className={s.orb}><Icon size={26} strokeWidth={2.5}/></span>
                <strong>{node.title}</strong>
                <small>{node.status_label}{node.review_due ? ' · 复习到期' : ''}</small>
              </button>
            )
          })}
        </div>
        <aside className={s.legend} aria-label="地图连线说明">
          <span><i className={s.legendRoute}/>建议学习顺序</span>
          <span><i className={s.legendPrerequisite}/>已确认先修关系</span>
        </aside>
      </div>
      <footer className={s.footer}>
        <span><RefreshCcw size={13}/>地图移动不修改课程顺序；如需调整课程，请进入路线草案画布。</span>
        <span>上一个：{activeIndex > 0 ? layout.points[activeIndex - 1]?.node.title : '起点'}
          {' · '}下一个：{layout.points[activeIndex + 1]?.node.title ?? '终点'}</span>
        <span>{layout.points.length} 个节点 · {stages.length} 个阶段</span>
      </footer>
    </section>
  )
}
