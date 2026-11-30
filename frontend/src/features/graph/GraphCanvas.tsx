import {
  forwardRef,
  useEffect,
  useImperativeHandle,
  useLayoutEffect,
  useRef,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
} from 'react'
import type { GraphEdge, GraphNode } from '../../services/graphApi'
import { LEVEL_LABEL, pct } from '../mastery/masteryModel'
import { ForceLayout } from './forceLayout'
import { edgeMeta, nodeLevel, nodeMaterialSlot, nodeRadius, type ColorMode } from './graphModel'
import s from './graph.module.css'

/*
 * Canvas renderer for the knowledge graph.
 *
 * Everything is drawn in screen space (positions are transformed, strokes
 * are not), so hairlines stay 1px and arrowheads keep their size at any zoom.
 * The frame loop only runs while something moves — physics settling, a
 * camera glide, an emphasis fade, particles on highlighted prerequisites —
 * and stops when the picture is still.
 *
 * Colours come from CSS custom properties on the stage (graph.module.css),
 * resolved to RGB once per theme so alpha can be varied per mark.
 */

type RGB = [number, number, number]

interface Palette {
  bg: RGB
  dot: RGB
  text: RGB
  textStrong: RGB
  edge: RGB
  ink: RGB
  live: RGB
  danger: RGB
  pending: RGB
  /** index 0 = no evidence, 1–5 = mastery steps */
  m: RGB[]
  cat: RGB[]
  nebula: RGB[]
  other: RGB
}

interface Cam {
  x: number
  y: number
  k: number
}

export interface Insets {
  top: number
  right: number
  bottom: number
  left: number
}

type Gesture =
  | { kind: 'node'; id: number; x0: number; y0: number; moved: boolean }
  | { kind: 'pan'; x0: number; y0: number; cam: Cam; moved: boolean }
  | { kind: 'pinch'; d0: number; cam: Cam; anchor: { x: number; y: number } }

interface ScreenNode {
  x: number
  y: number
  r: number
  /** grow-in progress 0–1 */
  g: number
}

export interface GraphCanvasHandle {
  zoomBy: (factor: number) => void
  fit: () => void
  focusNode: (id: number) => void
  relayout: () => void
}

export type GraphFocusFilter = 'all' | 'weak' | 'pending'

interface Props {
  nodes: GraphNode[]
  edges: GraphEdge[]
  materials?: Array<{ id: number; title: string }>
  colorMode: ColorMode
  focusFilter?: GraphFocusFilter
  slots: Map<number, number>
  selectedId: number | null
  /** centre of a local view */
  focusId: number | null
  insets: Insets
  reducedMotion: boolean
  /** refetching: hold the frame, slightly dimmed */
  busy?: boolean
  onSelect: (id: number | null) => void
  onEdgeSelect?: (edge: GraphEdge) => void
  ariaLabel: string
}

const K_MIN = 0.1
const K_MAX = 4
const CURVE = 0.1
const TAU = Math.PI * 2
const DIM = 0.13
// Decorative motion is bounded; selection/evidence remain visible after it stops.
const MOTION_MS = 2200
const MAX_LABELS = 220

type Box = [number, number, number, number, number]
/** Screen-space broad phase: only nearby rectangles require exact collision tests. */
export class GraphBoxIndex {
  private cells = new Map<string, Box[]>()
  checks = 0
  private keys(b: Box): string[] {
    const keys: string[] = []
    for (let x = Math.floor(b[0] / 64); x <= Math.floor(b[2] / 64); x++)
      for (let y = Math.floor(b[1] / 64); y <= Math.floor(b[3] / 64); y++) keys.push(`${x},${y}`)
    return keys
  }
  add(b: Box) {
    for (const key of this.keys(b)) {
      const cell = this.cells.get(key) ?? []
      cell.push(b)
      this.cells.set(key, cell)
    }
  }
  hits(b: Box): boolean {
    const seen = new Set<Box>()
    for (const key of this.keys(b)) for (const other of this.cells.get(key) ?? []) {
      if (other[4] === b[4] || seen.has(other)) continue
      seen.add(other)
      this.checks++
      if (b[0] < other[2] && b[2] > other[0] && b[1] < other[3] && b[3] > other[1]) return true
    }
    return false
  }
}

const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v))
const smoothstep = (a: number, b: number, v: number) => {
  const t = clamp((v - a) / (b - a), 0, 1)
  return t * t * (3 - 2 * t)
}
const easeOut = (t: number) => 1 - Math.pow(1 - t, 4)
const rgba = (c: RGB, a: number) => `rgba(${c[0]},${c[1]},${c[2]},${clamp(a, 0, 1).toFixed(3)})`

/* ---------------- Colours ---------------- */

let probe: CanvasRenderingContext2D | null | undefined
function toRgb(color: string, fallback: RGB): RGB {
  if (probe === undefined) {
    const c = document.createElement('canvas')
    c.width = 1
    c.height = 1
    probe = c.getContext('2d', { willReadFrequently: true })
  }
  if (!probe || !color) return fallback
  probe.clearRect(0, 0, 1, 1)
  probe.fillStyle = '#000'
  probe.fillStyle = color
  probe.fillRect(0, 0, 1, 1)
  const d = probe.getImageData(0, 0, 1, 1).data
  return [d[0], d[1], d[2]]
}

function readPalette(el: HTMLElement): Palette {
  const cs = getComputedStyle(el)
  const v = (name: string, fb: RGB) => toRgb(cs.getPropertyValue(name).trim(), fb)
  const grey: RGB = [140, 144, 156]
  return {
    bg: v('--g-bg', [244, 241, 234]),
    dot: v('--g-dot', [214, 210, 200]),
    text: v('--g-text', [72, 69, 63]),
    textStrong: v('--g-text-strong', [23, 22, 20]),
    edge: v('--g-edge', grey),
    ink: v('--g-ink', [23, 22, 20]),
    live: v('--g-live', [200, 65, 43]),
    danger: v('--g-danger', [174, 46, 59]),
    pending: v('--g-pending', [158, 94, 18]),
    m: [0, 1, 2, 3, 4, 5].map(i => v(`--g-m${i}`, grey)),
    cat: [1, 2, 3].map(i => v(`--g-cat${i}`, grey)),
    nebula: [
      v('--g-neb1', [94, 153, 112]),
      v('--g-neb2', [200, 65, 43]),
      v('--g-neb3', [158, 94, 18]),
    ],
    other: v('--g-other', grey),
  }
}

/* ---------------- Geometry ---------------- */

function quad(ax: number, ay: number, mx: number, my: number, bx: number, by: number, t: number): [number, number] {
  const u = 1 - t
  return [u * u * ax + 2 * u * t * mx + t * t * bx, u * u * ay + 2 * u * t * my + t * t * by]
}

function control(a: ScreenNode, b: ScreenNode): [number, number, number] {
  const dx = b.x - a.x
  const dy = b.y - a.y
  return [(a.x + b.x) / 2 - dy * CURVE, (a.y + b.y) / 2 + dx * CURVE, Math.hypot(dx, dy)]
}

function segDist(px: number, py: number, x1: number, y1: number, x2: number, y2: number): number {
  const dx = x2 - x1
  const dy = y2 - y1
  const l2 = dx * dx + dy * dy
  const t = l2 ? clamp(((px - x1) * dx + (py - y1) * dy) / l2, 0, 1) : 0
  return Math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))
}

function truncate(name: string, max = 16) {
  return name.length > max ? `${name.slice(0, max - 1)}…` : name
}

/* ---------------- Component ---------------- */

interface State {
  layout: ForceLayout
  cam: Cam
  anim: { from: Cam; to: Cam; start: number; dur: number } | null
  /** camera follows the settling layout until the user takes over */
  follow: boolean
  needsFit: boolean
  w: number
  h: number
  dpr: number
  palette: Palette | null
  font: string
  nodes: Map<number, GraphNode>
  edges: GraphEdge[]
  adj: Map<number, Set<number>>
  alpha: Map<number, number>
  heat: Map<number, number>
  hoverNode: number | null
  hoverEdge: number | null
  gesture: Gesture | null
  pointers: Map<number, { x: number; y: number }>
  /** last mouse position over the canvas, to re-check hover when the map moves under it */
  mouse: { x: number; y: number } | null
  raf: number
  last: number
  widths: Map<string, number>
  motionUntil: number
  revision: number
  grid: { key: string; canvas: HTMLCanvasElement } | null
  positions: { key: string; items: Map<number, ScreenNode> } | null
  labelCache: { key: string; items: Array<{ id: number; y: number; font: string; text: string; la: number; forced: boolean }> } | null
}

function createState(): State {
  return {
    layout: new ForceLayout(),
    cam: { x: 0, y: 0, k: 1 },
    anim: null,
    follow: true,
    needsFit: false,
    w: 0,
    h: 0,
    dpr: 1,
    palette: null,
    font: 'sans-serif',
    nodes: new Map(),
    edges: [],
    adj: new Map(),
    alpha: new Map(),
    heat: new Map(),
    hoverNode: null,
    hoverEdge: null,
    gesture: null,
    pointers: new Map(),
    mouse: null,
    raf: 0,
    last: 0,
    widths: new Map(),
    motionUntil: 0,
    revision: 0,
    grid: null,
    positions: null,
    labelCache: null,
  }
}

export const GraphCanvas = forwardRef<GraphCanvasHandle, Props>(function GraphCanvas(props, ref) {
  const wrapRef = useRef<HTMLDivElement>(null)
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const tipRef = useRef<HTMLDivElement>(null)
  const propsRef = useRef(props)
  propsRef.current = props
  const stRef = useRef<State | null>(null)
  if (!stRef.current) stRef.current = createState()
  const st = stRef.current
  const warmLayout = (ticks: number) => {
    // A pinned drag keeps alphaTarget above the settling threshold. Never burn
    // the synchronous warm-up budget trying to settle it during a data/pref update.
    if (st.gesture?.kind !== 'node' || !st.gesture.moved) st.layout.warm(ticks)
  }

  /* ---- camera ---- */

  const kr = () => Math.pow(st.cam.k, 0.72)
  const origin = () => ({ ox: st.w / 2 - st.cam.x * st.cam.k, oy: st.h / 2 - st.cam.y * st.cam.k })
  const toWorld = (x: number, y: number) => ({ x: st.cam.x + (x - st.w / 2) / st.cam.k, y: st.cam.y + (y - st.h / 2) / st.cam.k })

  const viewCentre = () => {
    const ins = propsRef.current.insets
    return { x: ins.left + (st.w - ins.left - ins.right) / 2, y: ins.top + (st.h - ins.top - ins.bottom) / 2 }
  }

  /** Camera that frames `b` inside the part of the stage the overlays leave free. */
  const frameBounds = (b: { minX: number; minY: number; maxX: number; maxY: number }, kMax = 1.6): Cam => {
    const ins = propsRef.current.insets
    const vw = Math.max(120, st.w - ins.left - ins.right)
    const vh = Math.max(120, st.h - ins.top - ins.bottom)
    const bw = Math.max(40, b.maxX - b.minX)
    const bh = Math.max(40, b.maxY - b.minY)
    const k = clamp(Math.min((vw - 72) / bw, (vh - 72) / bh), K_MIN, kMax)
    const c = viewCentre()
    return { k, x: (b.minX + b.maxX) / 2 - (c.x - st.w / 2) / k, y: (b.minY + b.maxY) / 2 - (c.y - st.h / 2) / k }
  }

  const fitTarget = (): Cam | null => {
    const b = st.layout.bounds()
    return b ? frameBounds(b) : null
  }

  const animTo = (to: Cam, dur = 620) => {
    if (propsRef.current.reducedMotion) {
      st.cam = to
      st.anim = null
    } else {
      st.anim = { from: { ...st.cam }, to, start: performance.now(), dur }
    }
    request()
  }

  const zoomAt = (x: number, y: number, factor: number) => {
    const k = clamp(st.cam.k * factor, K_MIN, K_MAX)
    const w = toWorld(x, y)
    st.cam = { k, x: w.x - (x - st.w / 2) / k, y: w.y - (y - st.h / 2) / k }
  }

  const centreOn = (id: number, k: number): Cam | null => {
    const n = st.layout.byId.get(id)
    if (!n) return null
    const c = viewCentre()
    return { k, x: n.x! - (c.x - st.w / 2) / k, y: n.y! - (c.y - st.h / 2) / k }
  }

  /** Glide just enough to bring a concept out from under the overlays. */
  const ensureVisible = (id: number) => {
    const n = st.layout.byId.get(id)
    if (!n || !st.w) return
    const { ox, oy } = origin()
    const x = n.x! * st.cam.k + ox
    const y = n.y! * st.cam.k + oy
    const ins = propsRef.current.insets
    const m = 40
    if (x < ins.left + m || x > st.w - ins.right - m || y < ins.top + m || y > st.h - ins.bottom - m) {
      const to = centreOn(id, st.cam.k)
      if (to) {
        st.follow = false
        animTo(to)
      }
    }
  }

  /* ---- frame loop ---- */

  const request = () => {
    if (!document.hidden && !st.raf) st.raf = requestAnimationFrame(frame)
  }

  const screenNodes = (now: number): Map<number, ScreenNode> => {
    const { ox, oy } = origin()
    const k = st.cam.k
    const scale = kr()
    const reduced = propsRef.current.reducedMotion
    const growing = !reduced && st.layout.nodes.some(n => now - n.born < 460)
    const key = `${st.revision}|${ox}|${oy}|${k}`
    if (!growing && st.positions?.key === key) return st.positions.items
    const out = new Map<number, ScreenNode>()
    for (const ln of st.layout.nodes) {
      const g = reduced ? 1 : easeOut(clamp((now - ln.born) / 460, 0, 1))
      out.set(ln.id, { x: ln.x! * k + ox, y: ln.y! * k + oy, r: Math.max(1.8, ln.r * scale) * (0.3 + 0.7 * g), g })
    }
    st.positions = { key: growing ? '' : key, items: out }
    return out
  }

  /** The concept (and its neighbours) currently in the spotlight. */
  const spotlight = (): Set<number> | null => {
    const p = propsRef.current
    // In a local view the whole neighbourhood is the context: it fades by distance instead (see restAlpha).
    if (st.hoverNode === null && st.hoverEdge === null && p.focusId !== null && p.selectedId === p.focusId) return null
    const active = st.hoverNode ?? (p.selectedId !== null && st.nodes.has(p.selectedId) ? p.selectedId : null)
    if (active !== null) return new Set([active, ...(st.adj.get(active) ?? [])])
    if (st.hoverEdge !== null) {
      const e = st.edges.find(x => x.id === st.hoverEdge)
      if (e) return new Set([e.from, e.to])
    }
    if (p.focusFilter === 'weak') {
      const set = new Set<number>()
      for (const [id, n] of st.nodes) {
        if (n.has_evidence && n.mastery < 55) set.add(id)
      }
      return set.size > 0 ? set : null
    }
    if (p.focusFilter === 'pending') {
      const set = new Set<number>()
      for (const [id, n] of st.nodes) {
        if (n.review_status === 'pending') set.add(id)
      }
      return set.size > 0 ? set : null
    }
    return null
  }

  const isHot = (e: GraphEdge): boolean => {
    const p = propsRef.current
    const active = st.hoverNode ?? p.selectedId
    return st.hoverEdge === e.id || (active !== null && (e.from === active || e.to === active))
  }

  /** Resting emphasis: full in the global view, fading with distance from the centre of a local view. */
  const restAlpha = (id: number): number => {
    const hops = propsRef.current.focusId !== null ? st.nodes.get(id)?.hops : null
    if (hops === null || hops === undefined || hops <= 1) return 1
    return hops === 2 ? 0.62 : 0.4
  }

  const easeEmphasis = (dt: number): boolean => {
    const lit = spotlight()
    const rate = propsRef.current.reducedMotion ? 1 : 1 - Math.exp(-dt / 90)
    let moving = false
    for (const id of st.nodes.keys()) {
      const target = lit ? (lit.has(id) ? 1 : DIM) : restAlpha(id)
      const cur = st.alpha.get(id) ?? 1
      const next = cur + (target - cur) * rate
      st.alpha.set(id, Math.abs(target - next) < 0.004 ? target : next)
      if (Math.abs(target - next) >= 0.004) moving = true
    }
    for (const e of st.edges) {
      const target = isHot(e) ? 1 : 0
      const cur = st.heat.get(e.id) ?? 0
      const next = cur + (target - cur) * rate
      st.heat.set(e.id, Math.abs(target - next) < 0.004 ? target : next)
      if (Math.abs(target - next) >= 0.004) moving = true
    }
    return moving
  }

  const followLayout = () => {
    const t = fitTarget()
    if (!t) return
    const a = 0.1
    st.cam = {
      x: st.cam.x + (t.x - st.cam.x) * a,
      y: st.cam.y + (t.y - st.cam.y) * a,
      k: Math.exp(Math.log(st.cam.k) + (Math.log(t.k) - Math.log(st.cam.k)) * a),
    }
  }

  const stepAnim = (now: number) => {
    const an = st.anim
    if (!an) return
    const t = clamp((now - an.start) / an.dur, 0, 1)
    const e = easeOut(t)
    st.cam = {
      x: an.from.x + (an.to.x - an.from.x) * e,
      y: an.from.y + (an.to.y - an.from.y) * e,
      k: Math.exp(Math.log(an.from.k) + (Math.log(an.to.k) - Math.log(an.from.k)) * e),
    }
    if (t >= 1) st.anim = null
  }

  function frame(now: number) {
    st.raf = 0
    if (document.hidden) return
    const dt = st.last ? Math.min(64, now - st.last) : 16
    st.last = now
    let again = false
    if (st.layout.tick()) {
      st.revision++
      again = true
      if (st.follow && !st.anim) followLayout()
    }
    if (st.anim) {
      stepAnim(now)
      again = true
    }
    // The map moved under a still mouse: what's under the cursor may have changed.
    if (again && st.mouse && !st.gesture) setHover(st.mouse.x, st.mouse.y)
    if (easeEmphasis(dt)) again = true
    if (draw(now)) again = true
    if (again) request()
    else st.last = 0
  }

  /* ---- drawing ---- */

  const measure = (ctx: CanvasRenderingContext2D, font: string, text: string) => {
    const key = `${font}|${text}`
    let w = st.widths.get(key)
    if (w === undefined) {
      ctx.font = font
      w = ctx.measureText(text).width
      st.widths.set(key, w)
    }
    return w
  }

  function draw(now: number): boolean {
    const cv = canvasRef.current
    const ctx = cv?.getContext('2d')
    const P = st.palette
    if (!cv || !ctx || !P || !st.w) return false
    const p = propsRef.current
    const { w, h, dpr } = st
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    ctx.clearRect(0, 0, w, h)

    // Cartographic dot-grid + faint coordinate crosshairs that pan and zoom with the map.
    const { ox, oy } = origin()
    const gridKey = `${w}|${h}|${dpr}|${ox}|${oy}|${st.cam.k}|${P.dot}`
    if (st.grid?.key !== gridKey) {
      const grid = st.grid?.canvas ?? document.createElement('canvas')
      if (grid.width !== cv.width) grid.width = cv.width
      if (grid.height !== cv.height) grid.height = cv.height
      const gc = grid.getContext('2d')
      if (gc) {
        gc.setTransform(dpr, 0, 0, dpr, 0, 0)
        gc.clearRect(0, 0, w, h)
        let step = 32 * st.cam.k
        while (step < 20) step *= 2
        while (step > 48) step /= 2
        gc.fillStyle = rgba(P.dot, 0.72)
        for (let x = ((ox % step) + step) % step; x < w; x += step) {
          for (let y = ((oy % step) + step) % step; y < h; y += step) gc.fillRect(x - 0.65, y - 0.65, 1.3, 1.3)
        }
        st.grid = { key: gridKey, canvas: grid }
      }
    }
    if (st.grid) ctx.drawImage(st.grid.canvas, 0, 0, w, h)

    const pos = screenNodes(now)
    const dim = p.busy ? 0.55 : 1
    const inView = (x: number, y: number, m: number) => x > -m && x < w + m && y > -m && y < h + m
    let flowing = false
    const decorative = !p.reducedMotion && now < st.motionUntil
    const growing = !p.reducedMotion && st.layout.nodes.some(n => now - n.born < 460)

    /* Celestial material nebula territories (group nodes by their primary material) */
    if (p.materials && p.materials.length > 0 && st.nodes.size >= 3) {
      const materialTitleById = new Map(p.materials.map(m => [m.id, m.title]))
      const clusters = new Map<number, Array<ScreenNode>>()
      for (const [id, q] of pos) {
        const n = st.nodes.get(id)
        const mid = n?.material_ids?.[0]
        if (!mid) continue
        let bucket = clusters.get(mid)
        if (!bucket) {
          bucket = []
          clusters.set(mid, bucket)
        }
        bucket.push(q)
      }
      const rankedClusters = [...clusters.entries()]
        .filter(([, pts]) => pts.length >= 2)
        .sort((a, b) => b[1].length - a[1].length)
        .slice(0, 4)

      rankedClusters.forEach(([mid, pts], idx) => {
        let sumX = 0
        let sumY = 0
        for (const pt of pts) {
          sumX += pt.x
          sumY += pt.y
        }
        const cx = sumX / pts.length
        const cy = sumY / pts.length
        let maxDx = 36
        let maxDy = 36
        for (const pt of pts) {
          maxDx = Math.max(maxDx, Math.abs(pt.x - cx) + pt.r + 32)
          maxDy = Math.max(maxDy, Math.abs(pt.y - cy) + pt.r + 32)
        }
        const rx = clamp(maxDx * 1.12, 58, Math.max(w, h) * 0.44)
        const ry = clamp(maxDy * 1.12, 48, Math.max(w, h) * 0.42)
        if (!inView(cx, cy, Math.max(rx, ry) + 40)) return
        const nebColor = P.nebula[idx % P.nebula.length]

        // Soft radial nebula wash
        ctx.save()
        ctx.translate(cx, cy)
        ctx.scale(1, ry / rx)
        const grad = ctx.createRadialGradient(0, 0, rx * 0.12, 0, 0, rx)
        grad.addColorStop(0, rgba(nebColor, 0.11 * dim))
        grad.addColorStop(0.65, rgba(nebColor, 0.045 * dim))
        grad.addColorStop(1, rgba(nebColor, 0))
        ctx.fillStyle = grad
        ctx.beginPath()
        ctx.arc(0, 0, rx, 0, TAU)
        ctx.fill()
        ctx.restore()

        // Delicate dashed territorial contour
        ctx.save()
        ctx.setLineDash([4, 6])
        ctx.strokeStyle = rgba(nebColor, 0.28 * dim)
        ctx.lineWidth = 1
        ctx.beginPath()
        ctx.ellipse(cx, cy, rx * 0.94, ry * 0.94, 0, 0, TAU)
        ctx.stroke()
        ctx.restore()

        const title = materialTitleById.get(mid)
        if (title && st.cam.k > 0.35) {
          const label = truncate(title, 18)
          ctx.font = `600 11px ${st.font}`
          ctx.textAlign = 'center'
          ctx.textBaseline = 'bottom'
          ctx.fillStyle = rgba(nebColor, 0.72 * dim)
          ctx.fillText(label, cx, cy - ry * 0.94 - 5)
        }
      })
    }

    /* edges: resting ones first, highlighted ones on top */
    ctx.lineCap = 'round'
    for (const pass of [0, 1]) {
      for (const e of st.edges) {
        const a = pos.get(e.from)
        const b = pos.get(e.to)
        if (!a || !b) continue
        const heat = st.heat.get(e.id) ?? 0
        if ((pass === 1) !== heat > 0.02) continue
        if (!inView(a.x, a.y, 400) && !inView(b.x, b.y, 400)) continue
        const [mx, my, len] = control(a, b)
        if (len < 1) continue
        const meta = edgeMeta(e.type)
        const color = e.type === 'prerequisite_of' ? P.ink : e.type === 'contradicts' ? P.danger : P.edge
        const rest = e.type === 'prerequisite_of' ? 0.4 : e.type === 'contradicts' ? 0.45 : 0.3
        const ends = Math.min(st.alpha.get(e.from) ?? 1, st.alpha.get(e.to) ?? 1)
        const alpha = (rest + (0.92 - rest) * heat) * Math.max(ends, heat) * dim * Math.min(a.g, b.g)
        if (alpha < 0.01) continue
        ctx.setLineDash(e.review_status === 'pending' ? [4, 4] : [])
        ctx.beginPath()
        ctx.moveTo(a.x, a.y)
        ctx.quadraticCurveTo(mx, my, b.x, b.y)
        ctx.strokeStyle = rgba(color, alpha)
        ctx.lineWidth = 1 + 0.75 * heat
        ctx.stroke()
        ctx.setLineDash([])

        if (meta.directed && len > a.r + b.r + 12) {
          const t = 1 - (b.r + 2.5) / len
          const [tx, ty] = quad(a.x, a.y, mx, my, b.x, b.y, t)
          const [px, py] = quad(a.x, a.y, mx, my, b.x, b.y, t - 0.02)
          const dl = Math.hypot(tx - px, ty - py) || 1
          const ux = (tx - px) / dl
          const uy = (ty - py) / dl
          const size = 5.2 + 1.4 * heat
          ctx.beginPath()
          ctx.moveTo(tx, ty)
          ctx.lineTo(tx - ux * size - uy * size * 0.55, ty - uy * size + ux * size * 0.55)
          ctx.lineTo(tx - ux * size + uy * size * 0.55, ty - uy * size - ux * size * 0.55)
          ctx.closePath()
          ctx.fillStyle = rgba(color, alpha)
          ctx.fill()

          // Light travelling from the prerequisite to what it unlocks.
          if (heat > 0.5 && decorative) {
            flowing = true
            const t0 = (a.r + 2) / len
            for (let j = 0; j < 2; j += 1) {
              const phase = (now / 1700 + j / 2 + (e.id % 7) / 7) % 1
              const [qx, qy] = quad(a.x, a.y, mx, my, b.x, b.y, t0 + (t - t0) * phase)
              const fade = Math.sin(phase * Math.PI)
              ctx.beginPath()
              ctx.arc(qx, qy, 2.1, 0, TAU)
              ctx.fillStyle = rgba(color, 0.9 * heat * fade)
              ctx.fill()
              ctx.beginPath()
              ctx.arc(qx, qy, 5, 0, TAU)
              ctx.fillStyle = rgba(color, 0.14 * heat * fade)
              ctx.fill()
            }
          }
        }
      }
    }

    /* nodes: celestial star cores + mastery progress halo arcs */
    const order = [...pos.keys()].sort((x, y) => (st.alpha.get(x) ?? 1) - (st.alpha.get(y) ?? 1))
    for (const id of order) {
      const q = pos.get(id)!
      const n = st.nodes.get(id)
      if (!n || !inView(q.x, q.y, q.r + 32)) continue
      const a = (st.alpha.get(id) ?? 1) * dim * (0.2 + 0.8 * q.g)
      const selected = id === p.selectedId
      const hovered = id === st.hoverNode
      const focus = id === p.focusId
      const level = nodeLevel(n)
      const isWeak = n.has_evidence && n.mastery < 55
      const isHub = n.degree >= 4
      const r = q.r * (hovered ? 1.14 : 1)
      const coreR = Math.max(2.6, r * 0.78)
      const haloR = r + 3.2

      // Soft ambient aura for hubs, weak alerts, selected or focus concepts
      if (selected || focus || isHub || (isWeak && a > 0.5)) {
        const auraColor = isWeak ? P.live : selected || focus ? P.ink : P.m[Math.max(3, level)]
        const auraRadius = r + (selected ? 24 : isHub ? 18 : 15)
        const auraAlpha = (selected ? 0.28 : isWeak ? 0.16 : 0.11) * a
        const halo = ctx.createRadialGradient(q.x, q.y, coreR * 0.4, q.x, q.y, auraRadius)
        halo.addColorStop(0, rgba(auraColor, auraAlpha))
        halo.addColorStop(1, rgba(auraColor, 0))
        ctx.fillStyle = halo
        ctx.beginPath()
        ctx.arc(q.x, q.y, auraRadius, 0, TAU)
        ctx.fill()
      }

      // Subtle breathing radar ring for weak or selected concepts
      if ((selected || (isWeak && p.focusFilter === 'weak')) && decorative && a > 0.5) {
        flowing = true
        const phase = (now / 2200 + (id % 5) / 5) % 1
        const pulseR = haloR + 2 + phase * 12
        ctx.beginPath()
        ctx.arc(q.x, q.y, pulseR, 0, TAU)
        ctx.strokeStyle = rgba(isWeak ? P.live : P.ink, (1 - phase) * 0.42 * a)
        ctx.lineWidth = 1.2
        ctx.stroke()
      }

      // Outer mastery progress track + arc
      if (n.review_status === 'pending') {
        ctx.setLineDash([2.8, 2.8])
        ctx.beginPath()
        ctx.arc(q.x, q.y, haloR, 0, TAU)
        ctx.strokeStyle = rgba(P.pending, 0.92 * a)
        ctx.lineWidth = 1.6
        ctx.stroke()
        ctx.setLineDash([])
      } else if (n.has_evidence) {
        ctx.beginPath()
        ctx.arc(q.x, q.y, haloR, 0, TAU)
        ctx.strokeStyle = rgba(P.dot, 0.55 * a)
        ctx.lineWidth = 1.4
        ctx.stroke()

        const arcColor = isWeak ? P.live : P.m[Math.max(1, level)]
        const sweep = clamp(n.mastery / 100, 0.08, 1) * TAU
        ctx.beginPath()
        ctx.arc(q.x, q.y, haloR, -Math.PI / 2, -Math.PI / 2 + sweep)
        ctx.strokeStyle = rgba(arcColor, 0.92 * a)
        ctx.lineWidth = 2.1
        ctx.stroke()
      }

      // Inner star core
      let fill: RGB | null
      if (p.colorMode === 'material') {
        const slot = nodeMaterialSlot(n, p.slots)
        fill = slot === null ? P.other : P.cat[slot]
      } else {
        fill = level === 0 ? null : isWeak ? P.live : P.m[level]
      }
      ctx.beginPath()
      ctx.arc(q.x, q.y, coreR, 0, TAU)
      if (fill && n.review_status !== 'pending') {
        ctx.fillStyle = rgba(fill, a)
        ctx.fill()
        ctx.lineWidth = 1.4
        ctx.strokeStyle = rgba(P.bg, 0.92 * a)
        ctx.stroke()
        // Star glint specular highlight
        if (coreR >= 4.5) {
          ctx.beginPath()
          ctx.arc(q.x - coreR * 0.28, q.y - coreR * 0.28, Math.max(1.2, coreR * 0.22), 0, TAU)
          ctx.fillStyle = `rgba(255,255,255,${(0.55 * a).toFixed(3)})`
          ctx.fill()
        }
      } else {
        // Pending or no learning evidence yet: clean paper core with crisp outline
        ctx.fillStyle = rgba(P.bg, a)
        ctx.fill()
        ctx.lineWidth = 1.5
        ctx.strokeStyle = rgba(n.review_status === 'pending' ? P.pending : P.m[0], a)
        ctx.stroke()
      }

      if (selected || focus || hovered) {
        ctx.beginPath()
        ctx.arc(q.x, q.y, haloR + 2.8, 0, TAU)
        ctx.strokeStyle = selected ? rgba(P.ink, a) : focus ? rgba(P.ink, 0.6 * a) : rgba(P.textStrong, 0.45 * a)
        ctx.lineWidth = selected ? 1.8 : 1.2
        ctx.stroke()
      }
    }

    /* labels: always for the spotlight, otherwise as zoom makes room */
    const lit = spotlight()
    // Cache collision placement while only alpha/particles change, not geometry.
    const labelKey = `${st.revision}|${st.cam.x}|${st.cam.y}|${st.cam.k}|${w}|${h}|${p.selectedId}|${p.focusId}|${p.focusFilter}|${st.hoverNode}|${st.hoverEdge}|${st.font}`
    if (growing || st.labelCache?.key !== labelKey) {
      const labels: Array<{ id: number; prio: number; la: number; forced: boolean }> = []
      for (const [id, q] of pos) {
        if ((lit && !lit.has(id)) || !inView(q.x, q.y, 80)) continue
        const forced = id === p.selectedId || id === st.hoverNode || id === p.focusId || (lit?.has(id) ?? false)
        // Labels switch on as zoom makes room (bigger concepts first).
        const la = forced ? 1 : smoothstep(4.6, 5.6, q.r)
        if (la < 0.02) continue
        const activePriority = id === p.selectedId ? 1e7 : id === st.hoverNode ? 9e6 : id === p.focusId ? 8e6 : 0
        labels.push({ id, prio: (forced ? 1e6 : 0) + q.r * 100 + activePriority, la, forced })
      }
      labels.sort((x, y) => y.prio - x.prio)
      const collisions = new GraphBoxIndex()
      const items: NonNullable<State['labelCache']>['items'] = []
      // Other concepts are obstacles too: a label never sits on top of a node.
      for (const [id, q] of pos) if (inView(q.x, q.y, 40)) collisions.add([q.x - q.r, q.y - q.r, q.x + q.r, q.y + q.r, id])
      for (const l of labels.slice(0, MAX_LABELS)) {
        const q = pos.get(l.id)!
        const n = st.nodes.get(l.id)!
        const strong = l.id === p.selectedId || l.id === st.hoverNode
        const font = `${strong ? 600 : 500} ${strong ? 13 : 12}px ${st.font}`
        const text = truncate(n.name, strong ? 24 : 16)
        const tw = measure(ctx, font, text)
        // Below the node first, above it if that's taken; only the selected/hovered label may overlap.
        const gap = q.r + (n.review_status === 'pending' ? 8 : 5)
        let y = q.y + gap
        let box: Box = [0, 0, 0, 0, l.id]
        const free = (top: number) => {
          box = [q.x - tw / 2 - 3, top - 1, q.x + tw / 2 + 3, top + 16, l.id]
          return !collisions.hits(box)
        }
        if (!free(y)) {
          if (free(q.y - gap - 15)) y = q.y - gap - 15
          else if (strong) free(y)
          else continue
        }
        collisions.add(box)
        items.push({ id: l.id, y, font, text, la: l.la, forced: l.forced })
      }
      st.labelCache = { key: growing ? '' : labelKey, items }
    }
    ctx.textAlign = 'center'
    ctx.textBaseline = 'top'
    ctx.lineJoin = 'round'
    for (const l of st.labelCache.items) {
      const q = pos.get(l.id)!
      const { y, font, text } = l
      const alpha = l.la * (st.alpha.get(l.id) ?? 1) * dim * q.g
      ctx.font = font
      ctx.lineWidth = 4
      ctx.strokeStyle = rgba(P.bg, 0.9 * alpha)
      ctx.strokeText(text, q.x, y)
      ctx.fillStyle = rgba(l.forced ? P.textStrong : P.text, alpha)
      ctx.fillText(text, q.x, y)
    }
    return flowing || growing
  }

  /* ---- hit testing & tooltip ---- */

  const local = (e: { clientX: number; clientY: number }) => {
    const r = canvasRef.current!.getBoundingClientRect()
    return { x: e.clientX - r.left, y: e.clientY - r.top }
  }

  const nodeAt = (x: number, y: number): number | null => {
    const pos = screenNodes(performance.now())
    let best: number | null = null
    let bestD = Infinity
    for (const [id, q] of pos) {
      const d = Math.hypot(x - q.x, y - q.y)
      if (d <= Math.max(q.r + 5, 9) && d < bestD) {
        best = id
        bestD = d
      }
    }
    return best
  }

  const edgeAt = (x: number, y: number): number | null => {
    const pos = screenNodes(performance.now())
    let best: number | null = null
    let bestD = 5
    for (const e of st.edges) {
      const a = pos.get(e.from)
      const b = pos.get(e.to)
      if (!a || !b) continue
      const [mx, my] = control(a, b)
      if (x < Math.min(a.x, b.x, mx) - 6 || x > Math.max(a.x, b.x, mx) + 6) continue
      if (y < Math.min(a.y, b.y, my) - 6 || y > Math.max(a.y, b.y, my) + 6) continue
      let [px, py] = [a.x, a.y]
      for (let i = 1; i <= 12; i += 1) {
        const [qx, qy] = quad(a.x, a.y, mx, my, b.x, b.y, i / 12)
        const d = segDist(x, y, px, py, qx, qy)
        if (d < bestD) {
          bestD = d
          best = e.id
        }
        px = qx
        py = qy
      }
    }
    return best
  }

  const hideTip = () => {
    if (tipRef.current) tipRef.current.hidden = true
  }

  const showTip = (x: number, y: number) => {
    const tip = tipRef.current
    if (!tip) return
    let title = ''
    let meta = ''
    if (st.hoverNode !== null) {
      const n = st.nodes.get(st.hoverNode)
      if (!n) return hideTip()
      title = n.name
      const level = nodeLevel(n)
      meta = level === 0 ? '还没有学习记录' : `${LEVEL_LABEL[level]} · 掌握 ${pct(n.mastery)}`
      if (n.review_status === 'pending') meta += ' · 待确认'
    } else if (st.hoverEdge !== null) {
      const e = st.edges.find(x => x.id === st.hoverEdge)
      const from = e && st.nodes.get(e.from)
      const to = e && st.nodes.get(e.to)
      if (!e || !from || !to) return hideTip()
      const m = edgeMeta(e.type)
      title = `${from.name} ${m.directed ? '→' : '—'} ${to.name}`
      meta = e.type === 'prerequisite_of' ? `先学「${from.name}」再学「${to.name}」` : m.label
      if (e.review_status === 'pending') meta += ' · 待确认'
    } else {
      return hideTip()
    }
    // Labels are user data: text nodes only.
    const t = document.createElement('strong')
    t.textContent = title
    const m = document.createElement('span')
    m.textContent = meta
    tip.replaceChildren(t, m)
    tip.hidden = false
    const tw = tip.offsetWidth
    const th = tip.offsetHeight
    const left = clamp(x + 14, 8, st.w - tw - 8)
    const top = y + 18 + th > st.h - 8 ? y - th - 12 : y + 18
    tip.style.transform = `translate(${Math.round(left)}px, ${Math.round(top)}px)`
  }

  const setHover = (x: number, y: number) => {
    const id = nodeAt(x, y)
    const eid = id === null ? edgeAt(x, y) : null
    if (id !== st.hoverNode || eid !== st.hoverEdge) {
      st.hoverNode = id
      st.hoverEdge = eid
      st.motionUntil = performance.now() + MOTION_MS
      request()
    }
    const cv = canvasRef.current
    if (cv) cv.style.cursor = id !== null || eid !== null ? 'pointer' : 'grab'
    showTip(x, y)
  }

  const clearHover = () => {
    if (st.hoverNode !== null || st.hoverEdge !== null) {
      st.hoverNode = null
      st.hoverEdge = null
      request()
    }
    hideTip()
  }

  /* ---- pointer & keyboard ---- */

  const releaseDrag = () => {
    if (st.gesture?.kind === 'node' && st.gesture.moved) st.layout.dragEnd(st.gesture.id)
  }

  const beginPinch = () => {
    const [a, b] = [...st.pointers.values()]
    const x = (a.x + b.x) / 2
    const y = (a.y + b.y) / 2
    releaseDrag()
    st.gesture = { kind: 'pinch', d0: Math.max(1, Math.hypot(a.x - b.x, a.y - b.y)), cam: { ...st.cam }, anchor: toWorld(x, y) }
    st.follow = false
    clearHover()
  }

  const cancelGestures = () => {
    releaseDrag()
    const ids = [...st.pointers.keys()]
    st.gesture = null
    st.pointers.clear()
    st.mouse = null
    for (const id of ids) {
      const cv = canvasRef.current
      if (cv?.hasPointerCapture(id)) cv.releasePointerCapture(id)
    }
    if (canvasRef.current) canvasRef.current.style.cursor = 'grab'
    clearHover()
    request()
  }

  const onPointerDown = (e: ReactPointerEvent<HTMLCanvasElement>) => {
    if (e.button !== 0 && e.pointerType === 'mouse') return
    const pt = local(e)
    st.pointers.set(e.pointerId, pt)
    e.currentTarget.setPointerCapture(e.pointerId)
    st.anim = null
    if (st.pointers.size >= 2) {
      // Extra fingers do not replace the active pair or reset its anchor.
      if (st.pointers.size === 2) beginPinch()
      return
    }
    const id = nodeAt(pt.x, pt.y)
    st.gesture = id !== null ? { kind: 'node', id, x0: pt.x, y0: pt.y, moved: false } : { kind: 'pan', x0: pt.x, y0: pt.y, cam: { ...st.cam }, moved: false }
  }

  const onPointerMove = (e: ReactPointerEvent<HTMLCanvasElement>) => {
    const pt = local(e)
    if (st.pointers.has(e.pointerId)) st.pointers.set(e.pointerId, pt)
    if (e.pointerType === 'mouse') st.mouse = pt
    const g = st.gesture
    if (!g) {
      if (e.pointerType === 'mouse') setHover(pt.x, pt.y)
      return
    }
    if (!st.pointers.has(e.pointerId)) return
    if (g.kind === 'pinch') {
      if (st.pointers.size < 2) return
      const [p1, p2] = [...st.pointers.values()]
      const d = Math.hypot(p1.x - p2.x, p1.y - p2.y)
      const k = clamp(g.cam.k * d / g.d0, K_MIN, K_MAX)
      st.cam = {
        k,
        x: g.anchor.x - ((p1.x + p2.x) / 2 - st.w / 2) / k,
        y: g.anchor.y - ((p1.y + p2.y) / 2 - st.h / 2) / k,
      }
      st.follow = false
      request()
      return
    }
    const moved = Math.hypot(pt.x - g.x0, pt.y - g.y0) > 3
    if (g.kind === 'node') {
      if (!g.moved && moved) {
        g.moved = true
        st.follow = false
        st.layout.dragStart(g.id)
        hideTip()
        e.currentTarget.style.cursor = 'grabbing'
      }
      if (g.moved) {
        const w = toWorld(pt.x, pt.y)
        st.layout.dragTo(g.id, w.x, w.y)
        request()
      }
    } else {
      if (moved && !g.moved) {
        g.moved = true
        hideTip()
        e.currentTarget.style.cursor = 'grabbing'
      }
      if (g.moved) {
        st.cam = { ...st.cam, x: g.cam.x - (pt.x - g.x0) / st.cam.k, y: g.cam.y - (pt.y - g.y0) / st.cam.k }
        st.follow = false
        request()
      }
    }
  }

  const endGesture = (e: ReactPointerEvent<HTMLCanvasElement>, click: boolean) => {
    if (!st.pointers.has(e.pointerId)) return
    const pt = local(e)
    st.pointers.delete(e.pointerId)
    const g = st.gesture
    if (g?.kind === 'pinch') {
      if (st.pointers.size >= 2) beginPinch()
      else if (st.pointers.size === 1) {
        const [remaining] = st.pointers.values()
        // Resume panning, never turn a pinch release into an accidental node click.
        st.gesture = { kind: 'pan', x0: remaining.x, y0: remaining.y, cam: { ...st.cam }, moved: true }
      } else st.gesture = null
      if (e.currentTarget.hasPointerCapture(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId)
      request()
      return
    }
    st.gesture = null
    if (e.currentTarget.hasPointerCapture(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId)
    if (!g) return
    const p = propsRef.current
    if (g.kind === 'node') {
      if (g.moved) st.layout.dragEnd(g.id)
      else if (click) p.onSelect(g.id)
    } else if (!g.moved && click) {
      const eid = edgeAt(pt.x, pt.y)
      const edge = eid !== null ? st.edges.find(x => x.id === eid) : undefined
      if (edge && p.onEdgeSelect) p.onEdgeSelect(edge)
      else p.onSelect(null)
    }
    if (e.pointerType === 'mouse') setHover(pt.x, pt.y)
    request()
  }

  const onKeyDown = (e: ReactKeyboardEvent<HTMLCanvasElement>) => {
    const c = viewCentre()
    const pan = (dx: number, dy: number) => {
      st.follow = false
      animTo({ ...st.cam, x: st.cam.x + dx / st.cam.k, y: st.cam.y + dy / st.cam.k }, 260)
    }
    if (e.key === '+' || e.key === '=') {
      st.follow = false
      zoomAt(c.x, c.y, 1.25)
    } else if (e.key === '-' || e.key === '_') {
      st.follow = false
      zoomAt(c.x, c.y, 0.8)
    } else if (e.key === '0') {
      const t = fitTarget()
      if (t) animTo(t)
    } else if (e.key === 'ArrowLeft') pan(-90, 0)
    else if (e.key === 'ArrowRight') pan(90, 0)
    else if (e.key === 'ArrowUp') pan(0, -90)
    else if (e.key === 'ArrowDown') pan(0, 90)
    else return
    e.preventDefault()
    request()
  }

  /* ---- effects ---- */

  // Size: canvas backing store follows the stage at device pixel ratio.
  useLayoutEffect(() => {
    const wrap = wrapRef.current
    const cv = canvasRef.current
    if (!wrap || !cv) return
    const ro = new ResizeObserver(entries => {
      const box = entries[0].contentRect
      st.w = box.width
      st.h = box.height
      st.dpr = Math.min(2, window.devicePixelRatio || 1)
      cv.width = Math.round(st.w * st.dpr)
      cv.height = Math.round(st.h * st.dpr)
      cv.style.width = `${st.w}px`
      cv.style.height = `${st.h}px`
      if (st.needsFit) {
        st.needsFit = false
        const t = fitTarget()
        if (t) st.cam = t
      }
      request()
    })
    ro.observe(wrap)
    return () => ro.disconnect()
  }, [])

  // Palette and font, re-read whenever the theme flips.
  useEffect(() => {
    const read = () => {
      if (!wrapRef.current) return
      st.palette = readPalette(wrapRef.current)
      st.font = getComputedStyle(document.documentElement).getPropertyValue('--mx-font-sans').trim() || 'sans-serif'
      st.widths.clear()
      request()
    }
    read()
    let paletteFrame = 0
    const mo = new MutationObserver(() => {
      if (!paletteFrame) paletteFrame = requestAnimationFrame(() => {
        paletteFrame = 0
        read()
      })
    })
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ['data-mx-theme'] })
    return () => {
      mo.disconnect()
      if (paletteFrame) cancelAnimationFrame(paletteFrame)
    }
  }, [])

  // Wheel must be non-passive to keep the page from scrolling.
  useEffect(() => {
    const cv = canvasRef.current
    if (!cv) return
    const onWheel = (e: WheelEvent) => {
      e.preventDefault()
      const pt = local(e)
      const dy = e.deltaMode === 1 ? e.deltaY * 16 : e.deltaY
      st.anim = null
      st.follow = false
      zoomAt(pt.x, pt.y, Math.exp(-dy * (e.ctrlKey ? 0.01 : 0.0016)))
      st.mouse = pt
      setHover(pt.x, pt.y)
      request()
    }
    cv.addEventListener('wheel', onWheel, { passive: false })
    return () => cv.removeEventListener('wheel', onWheel)
  }, [])

  useEffect(
    () => {
      const visibility = () => {
        if (document.hidden) {
          cancelGestures()
          if (st.raf) cancelAnimationFrame(st.raf)
          st.raf = 0
          st.last = 0
        } else request()
      }
      window.addEventListener('blur', cancelGestures)
      document.addEventListener('visibilitychange', visibility)
      return () => {
        window.removeEventListener('blur', cancelGestures)
        document.removeEventListener('visibilitychange', visibility)
        cancelGestures()
        if (st.raf) cancelAnimationFrame(st.raf)
        st.raf = 0
      }
    },
    [],
  )

  // Data: reconcile the layout; positions survive, newcomers grow in.
  useEffect(() => {
    st.nodes = new Map(props.nodes.map(n => [n.id, n]))
    st.revision++
    st.edges = props.edges
    const adj = new Map<number, Set<number>>()
    for (const e of props.edges) {
      if (!adj.has(e.from)) adj.set(e.from, new Set())
      if (!adj.has(e.to)) adj.set(e.to, new Set())
      adj.get(e.from)!.add(e.to)
      adj.get(e.to)!.add(e.from)
    }
    st.adj = adj
    for (const id of [...st.alpha.keys()]) if (!st.nodes.has(id)) st.alpha.delete(id)
    const edgeIds = new Set(props.edges.map(e => e.id))
    for (const id of [...st.heat.keys()]) if (!edgeIds.has(id)) st.heat.delete(id)
    if (st.hoverNode !== null && !st.nodes.has(st.hoverNode)) st.hoverNode = null
    if (st.hoverEdge !== null && !edgeIds.has(st.hoverEdge)) st.hoverEdge = null

    const first = st.layout.nodes.length === 0
    const change = st.layout.setData(
      {
        nodes: props.nodes.map(n => ({ id: n.id, r: nodeRadius(n) })),
        links: props.edges.map(e => ({ id: e.id, from: e.from, to: e.to })),
      },
      performance.now(),
    )
    const reduced = propsRef.current.reducedMotion
    if (first && props.nodes.length) {
      warmLayout(reduced ? 2000 : 90)
      st.follow = true
      const t = st.w ? fitTarget() : null
      if (t) st.cam = t
      else st.needsFit = true
    } else if (change.added || change.removed) {
      st.follow = true
      if (reduced) {
        warmLayout(2000)
        const t = fitTarget()
        if (t) animTo(t)
      }
    }
    if (reduced && change.linksChanged) warmLayout(2000)
    request()
  }, [props.nodes, props.edges])

  // Selection: bring it into view; everything else just repaints.
  useEffect(() => {
    st.motionUntil = performance.now() + MOTION_MS
    if (props.selectedId !== null) ensureVisible(props.selectedId)
    request()
  }, [props.selectedId])

  useEffect(() => {
    st.motionUntil = performance.now() + MOTION_MS
    if (props.reducedMotion) {
      warmLayout(2000)
      st.revision++
      if (st.anim) st.cam = st.anim.to
      st.anim = null
    }
    request()
  }, [props.colorMode, props.slots, props.busy, props.focusId, props.focusFilter, props.materials, props.reducedMotion])

  useEffect(() => {
    if (props.selectedId !== null) ensureVisible(props.selectedId)
    request()
  }, [props.insets])

  useImperativeHandle(
    ref,
    () => ({
      zoomBy: (factor: number) => {
        st.follow = false
        const c = viewCentre()
        const k = clamp(st.cam.k * factor, K_MIN, K_MAX)
        const w = toWorld(c.x, c.y)
        animTo({ k, x: w.x - (c.x - st.w / 2) / k, y: w.y - (c.y - st.h / 2) / k }, 320)
      },
      fit: () => {
        const t = fitTarget()
        if (t) animTo(t)
      },
      focusNode: (id: number) => {
        st.follow = false
        const to = centreOn(id, clamp(Math.max(st.cam.k, 1.25), K_MIN, 2.2))
        if (to) animTo(to)
      },
      relayout: () => {
        st.layout.shuffle(performance.now())
        st.revision++
        st.follow = true
        st.anim = null
        if (propsRef.current.reducedMotion) {
          warmLayout(2000)
          const t = fitTarget()
          if (t) st.cam = t
        }
        request()
      },
    }),
    [],
  )

  return (
    <div ref={wrapRef} className={s.canvasWrap}>
      <canvas
        ref={canvasRef}
        className={s.canvas}
        role="img"
        aria-label={props.ariaLabel}
        aria-describedby="graph-canvas-help"
        tabIndex={0}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={e => endGesture(e, true)}
        onPointerCancel={e => endGesture(e, false)}
        onLostPointerCapture={e => endGesture(e, false)}
        onPointerLeave={e => {
          st.mouse = null
          if (!st.gesture && e.pointerType === 'mouse') clearHover()
        }}
        onKeyDown={onKeyDown}
      />
      <p id="graph-canvas-help" className="mx-visually-hidden">
        用加号、减号缩放，方向键平移，0 键适应窗口。用左上角的搜索框定位知识点，点选后在右侧面板查看关系。
      </p>
      <div ref={tipRef} className={s.tip} role="presentation" hidden />
    </div>
  )
})
