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
  danger: RGB
  pending: RGB
  /** index 0 = no evidence, 1–5 = mastery steps */
  m: RGB[]
  cat: RGB[]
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
  | { kind: 'pinch'; d0: number; k0: number }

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

interface Props {
  nodes: GraphNode[]
  edges: GraphEdge[]
  colorMode: ColorMode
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
    bg: v('--g-bg', [246, 247, 250]),
    dot: v('--g-dot', [214, 217, 224]),
    text: v('--g-text', [90, 96, 112]),
    textStrong: v('--g-text-strong', [40, 44, 58]),
    edge: v('--g-edge', grey),
    ink: v('--g-ink', [60, 90, 160]),
    danger: v('--g-danger', [190, 60, 50]),
    pending: v('--g-pending', [180, 120, 40]),
    m: [0, 1, 2, 3, 4, 5].map(i => v(`--g-m${i}`, grey)),
    cat: [1, 2, 3].map(i => v(`--g-cat${i}`, grey)),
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
    if (!st.raf) st.raf = requestAnimationFrame(frame)
  }

  const screenNodes = (now: number): Map<number, ScreenNode> => {
    const { ox, oy } = origin()
    const k = st.cam.k
    const scale = kr()
    const reduced = propsRef.current.reducedMotion
    const out = new Map<number, ScreenNode>()
    for (const ln of st.layout.nodes) {
      const g = reduced ? 1 : easeOut(clamp((now - ln.born) / 460, 0, 1))
      out.set(ln.id, { x: ln.x! * k + ox, y: ln.y! * k + oy, r: Math.max(1.8, ln.r * scale) * (0.3 + 0.7 * g), g })
    }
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
    const dt = st.last ? Math.min(64, now - st.last) : 16
    st.last = now
    let again = false
    if (st.layout.tick()) {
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

    // Paper dot grid that pans and zooms with the map.
    const { ox, oy } = origin()
    let step = 30 * st.cam.k
    while (step < 18) step *= 2
    while (step > 44) step /= 2
    ctx.fillStyle = rgba(P.dot, 1)
    for (let x = ((ox % step) + step) % step; x < w; x += step) {
      for (let y = ((oy % step) + step) % step; y < h; y += step) ctx.fillRect(x - 0.65, y - 0.65, 1.3, 1.3)
    }

    const pos = screenNodes(now)
    const dim = p.busy ? 0.55 : 1
    const inView = (x: number, y: number, m: number) => x > -m && x < w + m && y > -m && y < h + m
    let flowing = false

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
          if (heat > 0.5 && !p.reducedMotion) {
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

    /* nodes: dimmed first so the spotlight sits on top */
    const order = [...pos.keys()].sort((x, y) => (st.alpha.get(x) ?? 1) - (st.alpha.get(y) ?? 1))
    for (const id of order) {
      const q = pos.get(id)!
      const n = st.nodes.get(id)
      if (!n || !inView(q.x, q.y, q.r + 24)) continue
      const a = (st.alpha.get(id) ?? 1) * dim * (0.2 + 0.8 * q.g)
      const selected = id === p.selectedId
      const hovered = id === st.hoverNode
      const focus = id === p.focusId
      const r = q.r * (hovered ? 1.14 : 1)

      if (selected || focus) {
        const halo = ctx.createRadialGradient(q.x, q.y, r * 0.5, q.x, q.y, r + 20)
        halo.addColorStop(0, rgba(P.ink, (selected ? 0.3 : 0.16) * a))
        halo.addColorStop(1, rgba(P.ink, 0))
        ctx.fillStyle = halo
        ctx.beginPath()
        ctx.arc(q.x, q.y, r + 20, 0, TAU)
        ctx.fill()
      }

      let fill: RGB | null
      if (p.colorMode === 'material') {
        const slot = nodeMaterialSlot(n, p.slots)
        fill = slot === null ? P.other : P.cat[slot]
      } else {
        const level = nodeLevel(n)
        fill = level === 0 ? null : P.m[level]
      }
      ctx.beginPath()
      ctx.arc(q.x, q.y, r, 0, TAU)
      if (fill) {
        ctx.fillStyle = rgba(fill, a)
        ctx.fill()
        ctx.lineWidth = 1.5
        ctx.strokeStyle = rgba(P.bg, 0.9 * a)
        ctx.stroke()
      } else {
        // No learning evidence yet: an empty ring.
        ctx.fillStyle = rgba(P.bg, a)
        ctx.fill()
        ctx.lineWidth = 1.5
        ctx.strokeStyle = rgba(P.m[0], a)
        ctx.stroke()
      }

      let ring = r + 3
      if (n.review_status === 'pending') {
        ctx.setLineDash([2.5, 2.5])
        ctx.beginPath()
        ctx.arc(q.x, q.y, ring, 0, TAU)
        ctx.strokeStyle = rgba(P.pending, 0.95 * a)
        ctx.lineWidth = 1.3
        ctx.stroke()
        ctx.setLineDash([])
        ring += 3
      }
      if (selected || focus || hovered) {
        ctx.beginPath()
        ctx.arc(q.x, q.y, ring + 1, 0, TAU)
        ctx.strokeStyle = selected ? rgba(P.ink, a) : focus ? rgba(P.ink, 0.6 * a) : rgba(P.textStrong, 0.45 * a)
        ctx.lineWidth = selected ? 2 : 1.3
        ctx.stroke()
      }
    }

    /* labels: always for the spotlight, otherwise as zoom makes room */
    const lit = spotlight()
    const labels: Array<{ id: number; prio: number; la: number; forced: boolean }> = []
    for (const [id, q] of pos) {
      const a = st.alpha.get(id) ?? 1
      if (a < 0.3 || !inView(q.x, q.y, 80)) continue
      const forced = id === p.selectedId || id === st.hoverNode || id === p.focusId || (lit?.has(id) ?? false)
      // Labels switch on as zoom makes room (bigger concepts first); the ramp is short so they never linger half-faded.
      const la = forced ? 1 : smoothstep(4.6, 5.6, q.r)
      if (la < 0.02) continue
      labels.push({ id, prio: (forced ? 1e6 : 0) + q.r * 100 + (id === p.selectedId ? 1e7 : 0), la, forced })
    }
    labels.sort((x, y) => y.prio - x.prio)
    const placed: Array<[number, number, number, number]> = []
    // Other concepts are obstacles too: a label never sits on top of a node.
    const obstacles: Array<[number, number, number, number, number]> = []
    for (const [id, q] of pos) if (inView(q.x, q.y, 40)) obstacles.push([q.x - q.r, q.y - q.r, q.x + q.r, q.y + q.r, id])
    ctx.textAlign = 'center'
    ctx.textBaseline = 'top'
    ctx.lineJoin = 'round'
    for (const l of labels.slice(0, 220)) {
      const q = pos.get(l.id)!
      const n = st.nodes.get(l.id)!
      const strong = l.id === p.selectedId || l.id === st.hoverNode
      const font = `${strong ? 600 : 500} ${strong ? 13 : 12}px ${st.font}`
      const text = truncate(n.name, strong ? 24 : 16)
      const tw = measure(ctx, font, text)
      // Below the node first, above it if that's taken; only the selected/hovered label may overlap.
      const gap = q.r + (n.review_status === 'pending' ? 8 : 5)
      let y = q.y + gap
      let box: [number, number, number, number] = [0, 0, 0, 0]
      const free = (top: number) => {
        box = [q.x - tw / 2 - 3, top - 1, q.x + tw / 2 + 3, top + 16]
        const hits = (b: ArrayLike<number>) => box[0] < b[2] && box[2] > b[0] && box[1] < b[3] && box[3] > b[1]
        return !placed.some(hits) && !obstacles.some(o => o[4] !== l.id && hits(o))
      }
      if (!free(y)) {
        if (free(q.y - gap - 15)) y = q.y - gap - 15
        else if (strong) free(y)
        else continue
      }
      placed.push(box)
      const alpha = l.la * (st.alpha.get(l.id) ?? 1) * dim * q.g
      ctx.font = font
      ctx.lineWidth = 4
      ctx.strokeStyle = rgba(P.bg, 0.9 * alpha)
      ctx.strokeText(text, q.x, y)
      ctx.fillStyle = rgba(l.forced ? P.textStrong : P.text, alpha)
      ctx.fillText(text, q.x, y)
    }
    return flowing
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

  const onPointerDown = (e: ReactPointerEvent<HTMLCanvasElement>) => {
    if (e.button !== 0 && e.pointerType === 'mouse') return
    const pt = local(e)
    st.pointers.set(e.pointerId, pt)
    e.currentTarget.setPointerCapture(e.pointerId)
    st.anim = null
    if (st.pointers.size === 2) {
      if (st.gesture?.kind === 'node' && st.gesture.moved) st.layout.dragEnd(st.gesture.id)
      const [p1, p2] = [...st.pointers.values()]
      st.gesture = { kind: 'pinch', d0: Math.hypot(p1.x - p2.x, p1.y - p2.y) || 1, k0: st.cam.k }
      hideTip()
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
    if (g.kind === 'pinch') {
      if (st.pointers.size < 2) return
      const [p1, p2] = [...st.pointers.values()]
      const d = Math.hypot(p1.x - p2.x, p1.y - p2.y)
      zoomAt((p1.x + p2.x) / 2, (p1.y + p2.y) / 2, (g.k0 * (d / g.d0)) / st.cam.k)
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
    const pt = local(e)
    st.pointers.delete(e.pointerId)
    const g = st.gesture
    if (g?.kind === 'pinch') {
      if (st.pointers.size === 0) st.gesture = null
      return
    }
    st.gesture = null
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
    const mo = new MutationObserver(() => requestAnimationFrame(read))
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ['data-mx-theme'] })
    return () => mo.disconnect()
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
    () => () => {
      if (st.raf) cancelAnimationFrame(st.raf)
      st.raf = 0
    },
    [],
  )

  // Data: reconcile the layout; positions survive, newcomers grow in.
  useEffect(() => {
    st.nodes = new Map(props.nodes.map(n => [n.id, n]))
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
      st.layout.warm(reduced ? 2000 : 90)
      st.follow = true
      const t = st.w ? fitTarget() : null
      if (t) st.cam = t
      else st.needsFit = true
    } else if (change.added || change.removed) {
      st.follow = true
      if (reduced) {
        st.layout.warm(2000)
        const t = fitTarget()
        if (t) animTo(t)
      }
    }
    request()
  }, [props.nodes, props.edges])

  // Selection: bring it into view; everything else just repaints.
  useEffect(() => {
    if (props.selectedId !== null) ensureVisible(props.selectedId)
    request()
  }, [props.selectedId])

  useEffect(() => {
    request()
  }, [props.colorMode, props.slots, props.busy, props.focusId])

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
        st.follow = true
        st.anim = null
        if (propsRef.current.reducedMotion) {
          st.layout.warm(2000)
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

