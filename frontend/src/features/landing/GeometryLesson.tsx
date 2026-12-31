import { useEffect, useId, useRef, useState, type CSSProperties } from 'react'
import { MoveHorizontal, Pause, Play, RotateCcw } from 'lucide-react'
import { tr } from '../../i18n'
import { BrandMark } from '../../ui'
import { cutBox, type Section } from '../coach/demoScenes'
import s from './geometryLesson.module.css'

const cube: Section = { v: 2, scene: 'section', half: [1, 1, 1], normal: [1, 1, 1], t: 0 }
const corner = -2.5
const initialAngle = Math.PI / 3
const points = (pts: number[][]) => pts.map(p => p.join(',')).join(' ')
const faces = [1, 2, 4].flatMap(bit => {
  const [a, b] = [1, 2, 4].filter(n => n !== bit)
  return [0, bit].map(i => [i, i + a, i + a + b, i + b])
})

/** The landing illustration and classroom card share the same intersection calculation. */
function Drawing({ cut }: { cut: ReturnType<typeof cutBox> }) {
  const id = useId()
  const [angle, setAngle] = useState(initialAngle)
  const drag = useRef<{ x: number; angle: number } | null>(null)
  const sin = Math.sin(angle), cos = Math.cos(angle)
  const tilt = .51, rise = Math.sqrt(1 - tilt * tilt)
  const project = ([x, y, z]: number[]) => [213 + 101 * (x * cos - y * sin), 182 - 101 * ((x * sin + y * cos) * tilt + z * rise)]
  const depth = ([x, y, z]: number[]) => z * tilt - (x * sin + y * cos) * rise
  const front = faces.filter(face => face.reduce((a, i) => a + depth(cut.vertices[i]), 0) > 1e-8)
  const edges = (near: boolean) => cut.edges.map(([i, j]) => {
    if (front.some(face => face.includes(i) && face.includes(j)) !== near) return null
    return <polyline key={`${i}:${j}`} points={points([project(cut.vertices[i]), project(cut.vertices[j])])}
      fill="none" stroke="currentColor" opacity={near ? .82 : .4} strokeWidth={near ? 1.7 : 1.3} strokeDasharray={near ? undefined : '5 5'} />
  })
  const polygon = cut.polygon.map(project)
  const right = polygon.reduce((a, b) => a[0] > b[0] ? a : b)
  const flat = cut.polygon.map(([x, y]) => [499 + x * 50, 169 - y * 50])
  const facet = (pts: number[][], r: number) => <g>
    <polygon points={points(pts)} fill={`url(#${id}-slice)`} stroke="var(--slice)" strokeWidth="2.5" strokeLinejoin="round" />
    <polygon points={points(pts)} fill={`url(#${id}-lines)`} />
    {pts.map(([x, y], i) => <circle key={i} cx={x} cy={y} r={r} fill="var(--slice)" stroke="var(--paper)" strokeWidth="2" />)}
  </g>
  return (
    <svg className={s.drawing} viewBox="0 0 600 372" role="group" tabIndex={0} aria-label={tr('左右拖动或按方向键旋转')}
      onKeyDown={e => {
        if (!['ArrowLeft', 'ArrowRight'].includes(e.key)) return
        e.preventDefault()
        setAngle(angle + (e.key === 'ArrowRight' ? .14 : -.14))
      }}
      onPointerDown={e => {
        if (!e.isPrimary || e.button) return
        e.currentTarget.setPointerCapture(e.pointerId)
        drag.current = { x: e.clientX, angle }
      }}
      onPointerMove={e => {
        if (e.isPrimary && drag.current) setAngle(drag.current.angle + (e.clientX - drag.current.x) * .012)
      }}
      onLostPointerCapture={() => { drag.current = null }}>
      <defs>
        <linearGradient id={`${id}-slice`} x1="0" y1="0" x2=".8" y2="1">
          <stop stopColor="#ffca69" stopOpacity=".95" /><stop offset="1" stopColor="#f06436" stopOpacity=".86" />
        </linearGradient>
        <linearGradient id={`${id}-glass`} x1="0" x2=".5" y2="1">
          <stop stopColor="var(--glass-top)" /><stop offset="1" stopColor="var(--glass-base)" />
        </linearGradient>
        <pattern id={`${id}-lines`} patternUnits="userSpaceOnUse" width="6" height="6" patternTransform="rotate(28)">
          <path d="M0 0V6" stroke="#fff6d4" strokeWidth="1" opacity=".65" />
        </pattern>
        <radialGradient id={`${id}-shade`}><stop stopColor="currentColor" stopOpacity=".21" /><stop offset="1" stopColor="currentColor" stopOpacity="0" /></radialGradient>
      </defs>
      <g aria-hidden="true">
        <ellipse cx="213" cy="340" rx="163" ry="22" fill={`url(#${id}-shade)`} />
        <g stroke="currentColor" fill="none" opacity=".32">
          <ellipse cx="213" cy="189" rx="207" ry="106" strokeDasharray="4 7" transform="rotate(-21 213 189)" />
          <circle cx="213" cy="182" r="178" strokeDasharray="1 7" strokeWidth="2" />
          <path d="M213 -10V368M15 182H405" strokeDasharray="9 5 2 5" />
        </g>
        {edges(false)}
        {front.map((face, i) => <polygon key={face.join()} points={points(face.map(k => project(cut.vertices[k])))}
          fill={`url(#${id}-glass)`} opacity={.36 + .19 * i} />)}
        {facet(polygon, 5.4)}
        {edges(true)}
        <path d={`M${right[0] + 8} ${right[1]} L411 169`} stroke="var(--slice)" opacity=".65" strokeDasharray="4 5" />
        <circle cx="499" cy="169" r="86" stroke="currentColor" strokeOpacity=".35" fill="var(--paper)" fillOpacity=".77" />
        <circle cx="499" cy="169" r="78" stroke="currentColor" strokeOpacity=".38" strokeDasharray="2 5" fill="none" />
        {facet(flat, 4.2)}
        <text x="499" y="287" textAnchor="middle">{tr('截面正视图')}</text>
        <path d="M77 274C36 280 56 309 120 320M109 310L121 320L105 325" fill="none" stroke="currentColor" opacity=".72" strokeWidth="1.7" strokeLinecap="round" />
        <text x="66" y="346" textAnchor="middle">{tr('左右拖动旋转')}</text>
      </g>
    </svg>
  )
}

export function GeometryLesson() {
  const [position, setPosition] = useState(0)
  const [playing, setPlaying] = useState(false)
  const frame = useRef<number | null>(null)
  const cut = cutBox(cube, position)
  const explanation = cut.points.length === 3 ? tr('靠近顶角，切到三条棱，切面是三角形。')
    : position === 0 ? tr('切过六条棱的中点，就得到正六边形。')
      : tr('三个角同时多出一条短边。现在有六条边了！')
  function stop() {
    if (frame.current !== null) cancelAnimationFrame(frame.current)
    frame.current = null
    setPlaying(false)
  }
  function play(from: number) {
    stop()
    const start = performance.now()
    setPlaying(true)
    setPosition(from)
    const tick = (now: number) => {
      const t = Math.min(1, (now - start) / 3900)
      setPosition(+(from * (.5 + .5 * Math.cos(t * Math.PI))).toFixed(3))
      if (t < 1) frame.current = requestAnimationFrame(tick)
      else stop()
    }
    frame.current = requestAnimationFrame(tick)
  }
  useEffect(() => {
    const motion = window.matchMedia?.('(prefers-reduced-motion: reduce)')
    if (motion && !motion.matches && !document.hidden) play(-1.7)
    const hide = () => { if (document.hidden) stop() }
    document.addEventListener('visibilitychange', hide)
    motion?.addEventListener?.('change', stop)
    return () => {
      if (frame.current !== null) cancelAnimationFrame(frame.current)
      document.removeEventListener('visibilitychange', hide)
      motion?.removeEventListener?.('change', stop)
    }
  }, [])
  const replay = position === 0
  return <figure className={s.lesson} aria-label={tr('立体几何课堂示例')}>
    <div className={s.question}>{tr('切面为什么会从三角形变成六边形？')}</div>
    <Drawing cut={cut} />
    <figcaption className={s.note}>
      <p><span><BrandMark size={20} sparkTone="live" /></span>{explanation}</p>
      <div className={s.controls}>
        <button type="button" aria-label={playing ? tr('暂停') : replay ? tr('重播') : tr('播放')}
          onClick={() => playing ? stop() : play(replay ? corner : position)}>
          {playing ? <Pause size={15} /> : replay ? <RotateCcw size={16} /> : <Play size={15} />}
        </button>
        <input type="range" min={corner} max={0} step={.001} value={position} aria-label={tr('平面位置')} aria-valuetext={explanation}
          style={{ '--progress': `${(1 - position / corner) * 100}%` } as CSSProperties}
          onKeyDown={e => {
            const delta = { ArrowLeft: -.1, ArrowDown: -.1, ArrowRight: .1, ArrowUp: .1 }[e.key]
            if (!delta) return
            e.preventDefault()
            stop()
            setPosition(Math.max(corner, Math.min(0, +(position + delta).toFixed(3))))
          }}
          onPointerDown={stop} onChange={e => { stop(); setPosition(e.currentTarget.valueAsNumber) }} />
        <span><MoveHorizontal size={15} aria-hidden />{tr('拖动试试')}</span>
      </div>
    </figcaption>
  </figure>
}
