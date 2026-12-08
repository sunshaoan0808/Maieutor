import {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type MouseEvent,
  type PointerEvent,
} from 'react'
import s from './mindmapCanvas.module.css'

export type MindmapLayoutMode = 'balanced' | 'right'

export interface MindmapCanvasHandle {
  zoomBy: (factor: number) => void
  fitView: () => void
}

export interface MindmapNode {
  id: string
  label: string
  depth: number
  branchIndex: number
  children: MindmapNode[]
}

export interface MindmapPalette {
  accent: string
  soft: string
  border: string
  text: string
  leafText: string
}

const LIGHT_PALETTES: MindmapPalette[] = [
  { accent: '#3D7A4A', soft: '#EDF4EE', border: '#BDD4C1', text: '#1D3A24', leafText: '#2A2825' },
  { accent: '#98610F', soft: '#F7EFE1', border: '#DEC69C', text: '#4E3108', leafText: '#2A2825' },
  { accent: '#35597C', soft: '#ECF2F7', border: '#B9CCE0', text: '#1A344D', leafText: '#2A2825' },
  { accent: '#A84438', soft: '#F8ECEA', border: '#E1BEB9', text: '#57201A', leafText: '#2A2825' },
  { accent: '#6B4E85', soft: '#F1ECF6', border: '#CFC1DE', text: '#342347', leafText: '#2A2825' },
]

const DARK_PALETTES: MindmapPalette[] = [
  { accent: '#68B47A', soft: '#1F3024', border: '#3A5E44', text: '#DCECE0', leafText: '#E2DDD4' },
  { accent: '#D8A24A', soft: '#31271A', border: '#6B5129', text: '#F3E4CB', leafText: '#E2DDD4' },
  { accent: '#7CAAD6', soft: '#1E2A36', border: '#3A5570', text: '#D9E8F6', leafText: '#E2DDD4' },
  { accent: '#DF7A6D', soft: '#34211F', border: '#6E3F39', text: '#F6DDD9', leafText: '#E2DDD4' },
  { accent: '#A889C7', soft: '#2B2335', border: '#57456B', text: '#E9E0F4', leafText: '#E2DDD4' },
]

const MIN_SCALE = 0.28
const MAX_SCALE = 2.6
const clampScale = (v: number) => Math.min(MAX_SCALE, Math.max(MIN_SCALE, v))

function cleanNodeLabel(raw: string): string {
  let text = raw.trim()
  text = text.replace(/:::[\w-]+/g, '').trim()
  if (/^::icon\(/i.test(text)) return ''
  const shaped = /^(?:[a-zA-Z_][\w-]*)?\s*(\(\(|\(\[|\{\{|\(\)|\[|\(|\)|\})([\s\S]+)$/.exec(text)
  if (shaped) {
    const open = shaped[1]
    const rest = shaped[2]
    const closeMap: Record<string, string> = {
      '((': '))',
      '([': '])',
      '{{': '}}',
      '[': ']',
      '(': ')',
      ')': '(',
      '}': '{',
    }
    const close = closeMap[open]
    if (close && rest.endsWith(close)) {
      text = rest.slice(0, -close.length).trim()
    }
  }
  if ((text.startsWith('"') && text.endsWith('"')) || (text.startsWith("'") && text.endsWith("'"))) {
    text = text.slice(1, -1).trim()
  }
  return text.replace(/<br\s*\/?>/gi, ' ').replace(/\s+/g, ' ').trim()
}

export function isMindmapSource(lang: string, code: string): boolean {
  if (lang.toLowerCase() === 'mindmap') return true
  return /^\s*mindmap\b/i.test(code)
}

export function parseMermaidMindmap(code: string): MindmapNode | null {
  const lines = code.replace(/\r\n/g, '\n').split('\n')
  const entries: Array<{ indent: number; label: string }> = []

  for (const rawLine of lines) {
    if (!rawLine.trim()) continue
    const trimmed = rawLine.trim()
    if (/^mindmap\b/i.test(trimmed)) continue
    if (trimmed.startsWith('%%')) continue
    if (/^::icon\(/i.test(trimmed)) continue
    const expanded = rawLine.replace(/\t/g, '  ')
    const indent = expanded.length - expanded.trimStart().length
    const label = cleanNodeLabel(trimmed)
    if (!label) continue
    entries.push({ indent, label })
  }

  if (entries.length < 2) return null

  const root: MindmapNode = {
    id: 'n0',
    label: entries[0].label,
    depth: 0,
    branchIndex: -1,
    children: [],
  }

  const stack: Array<{ indent: number; node: MindmapNode }> = [{ indent: entries[0].indent, node: root }]
  let branchCounter = 0

  for (let i = 1; i < entries.length; i++) {
    const { indent, label } = entries[i]
    while (stack.length > 1 && indent <= stack[stack.length - 1].indent) {
      stack.pop()
    }
    const parent = stack[stack.length - 1].node
    const depth = parent.depth + 1
    const branchIndex = depth === 1 ? branchCounter++ : parent.branchIndex
    const node: MindmapNode = {
      id: `n${i}`,
      label,
      depth,
      branchIndex,
      children: [],
    }
    parent.children.push(node)
    stack.push({ indent, node })
  }

  return root.children.length > 0 ? root : null
}

function estimateTextWidth(text: string, fontSize: number): number {
  let units = 0
  for (const ch of text) {
    if (/[\u2E80-\u9FFF\uF900-\uFAFF\uFF00-\uFFEF]/.test(ch)) {
      units += 1.04
    } else if (/[A-ZMW]/.test(ch)) {
      units += 0.72
    } else if (/[il1.,:;!|']/.test(ch)) {
      units += 0.36
    } else {
      units += 0.58
    }
  }
  return Math.ceil(units * fontSize)
}

function countDescendants(node: MindmapNode): number {
  let total = 0
  for (const child of node.children) {
    total += 1 + countDescendants(child)
  }
  return total
}

interface PositionedNode {
  node: MindmapNode
  side: 1 | -1 | 0
  x: number
  y: number
  w: number
  h: number
  collapsed: boolean
  hiddenCount: number
}

interface PositionedEdge {
  id: string
  fromX: number
  fromY: number
  toX: number
  toY: number
  depth: number
  branchIndex: number
}

interface MindmapLayout {
  nodes: PositionedNode[]
  edges: PositionedEdge[]
  width: number
  height: number
}

const PAD_X = 28
const PAD_Y = 20
const H_GAP = 38
const V_GAP = 8
const BRANCH_GAP = 18

function nodeMetrics(node: MindmapNode): { w: number; h: number; fontSize: number } {
  if (node.depth === 0) {
    const fontSize = 15
    const w = Math.max(96, Math.min(260, estimateTextWidth(node.label, fontSize) + 38))
    return { w, h: 40, fontSize }
  }
  if (node.depth === 1) {
    const fontSize = 13.5
    const w = Math.max(88, Math.min(240, estimateTextWidth(node.label, fontSize) + 32))
    return { w, h: 32, fontSize }
  }
  if (node.depth === 2) {
    const fontSize = 12.5
    const w = Math.max(76, Math.min(230, estimateTextWidth(node.label, fontSize) + 26))
    return { w, h: 28, fontSize }
  }
  const fontSize = 12
  const w = Math.max(64, Math.min(240, estimateTextWidth(node.label, fontSize) + 18))
  return { w, h: 25, fontSize }
}

export function layoutMindmap(
  root: MindmapNode,
  collapsedIds: Set<string>,
  mode: MindmapLayoutMode = 'balanced',
): MindmapLayout {
  const heightMap = new Map<string, number>()
  const widthMap = new Map<string, number>()
  const metricMap = new Map<string, { w: number; h: number; fontSize: number }>()

  const measure = (node: MindmapNode): { h: number; w: number } => {
    const m = nodeMetrics(node)
    metricMap.set(node.id, m)
    const isCollapsed = collapsedIds.has(node.id)
    if (isCollapsed || node.children.length === 0) {
      const ownW = m.w + (node.children.length > 0 ? 20 : 0)
      heightMap.set(node.id, m.h)
      widthMap.set(node.id, ownW)
      return { h: m.h, w: ownW }
    }
    const gap = node.depth === 0 ? BRANCH_GAP : V_GAP
    let totalH = 0
    let maxChildW = 0
    for (let i = 0; i < node.children.length; i++) {
      if (i > 0) totalH += gap
      const childDim = measure(node.children[i])
      totalH += childDim.h
      maxChildW = Math.max(maxChildW, childDim.w)
    }
    const h = Math.max(m.h, totalH)
    const w = m.w + H_GAP + maxChildW
    heightMap.set(node.id, h)
    widthMap.set(node.id, w)
    return { h, w }
  }

  measure(root)
  const rootM = metricMap.get(root.id)!
  const useBalanced = mode === 'balanced' && root.children.length >= 2

  const rightBranches: MindmapNode[] = []
  const leftBranches: MindmapNode[] = []
  if (useBalanced) {
    // Balance left & right sides by actual measured subtree height to avoid tall lopsided whitespace.
    let rAcc = 0
    let lAcc = 0
    for (const child of root.children) {
      const ch = heightMap.get(child.id)! + BRANCH_GAP
      if (rAcc <= lAcc) {
        rightBranches.push(child)
        rAcc += ch
      } else {
        leftBranches.push(child)
        lAcc += ch
      }
    }
  } else {
    rightBranches.push(...root.children)
  }

  const stackHeight = (list: MindmapNode[]) =>
    list.reduce((sum, n, i) => sum + (i > 0 ? BRANCH_GAP : 0) + heightMap.get(n.id)!, 0)
  const maxSpan = (list: MindmapNode[]) => list.reduce((mx, n) => Math.max(mx, widthMap.get(n.id)!), 0)

  const leftH = stackHeight(leftBranches)
  const rightH = stackHeight(rightBranches)
  const totalH = Math.max(rootM.h, leftH, rightH)
  const leftSpan = leftBranches.length > 0 ? maxSpan(leftBranches) + H_GAP : 0
  const rightSpan = rightBranches.length > 0 ? maxSpan(rightBranches) + H_GAP : 0

  const rootX = PAD_X + leftSpan
  const rootY = PAD_Y + (totalH - rootM.h) / 2

  const nodes: PositionedNode[] = [
    { node: root, side: 0, x: rootX, y: rootY, w: rootM.w, h: rootM.h, collapsed: false, hiddenCount: 0 },
  ]
  const edges: PositionedEdge[] = []

  const placeSubtree = (node: MindmapNode, side: 1 | -1, anchorX: number, topY: number) => {
    const m = metricMap.get(node.id)!
    const subH = heightMap.get(node.id)!
    const y = topY + (subH - m.h) / 2
    const x = side === 1 ? anchorX : anchorX - m.w
    const collapsed = collapsedIds.has(node.id)
    const hiddenCount = collapsed ? countDescendants(node) : 0
    nodes.push({ node, side, x, y, w: m.w, h: m.h, collapsed, hiddenCount })

    if (collapsed || node.children.length === 0) return

    let childrenTotal = 0
    for (let i = 0; i < node.children.length; i++) {
      if (i > 0) childrenTotal += V_GAP
      childrenTotal += heightMap.get(node.children[i].id)!
    }
    let childY = topY + (subH - childrenTotal) / 2
    const parentOutX = side === 1 ? x + m.w : x
    const parentOutY = node.depth >= 3 ? y + m.h - 2 : y + m.h / 2
    const childAnchorX = side === 1 ? x + m.w + H_GAP : x - H_GAP

    for (const child of node.children) {
      const childSubH = heightMap.get(child.id)!
      const childM = metricMap.get(child.id)!
      const childTop = childY + (childSubH - childM.h) / 2
      const childInY = child.depth >= 3 ? childTop + childM.h - 2 : childTop + childM.h / 2
      edges.push({
        id: `${node.id}-${child.id}`,
        fromX: parentOutX,
        fromY: parentOutY,
        toX: childAnchorX,
        toY: childInY,
        depth: child.depth,
        branchIndex: child.branchIndex,
      })
      placeSubtree(child, side, childAnchorX, childY)
      childY += childSubH + V_GAP
    }
  }

  const placeSideGroup = (list: MindmapNode[], side: 1 | -1, groupH: number) => {
    if (!list.length) return
    let curY = PAD_Y + (totalH - groupH) / 2
    const rootOutX = side === 1 ? rootX + rootM.w : rootX
    const rootOutY = rootY + rootM.h / 2
    const branchAnchorX = side === 1 ? rootOutX + H_GAP : rootOutX - H_GAP
    for (const branch of list) {
      const subH = heightMap.get(branch.id)!
      const m = metricMap.get(branch.id)!
      const branchTop = curY + (subH - m.h) / 2
      edges.push({
        id: `${root.id}-${branch.id}`,
        fromX: rootOutX,
        fromY: rootOutY,
        toX: branchAnchorX,
        toY: branchTop + m.h / 2,
        depth: 1,
        branchIndex: branch.branchIndex,
      })
      placeSubtree(branch, side, branchAnchorX, curY)
      curY += subH + BRANCH_GAP
    }
  }

  placeSideGroup(rightBranches, 1, rightH)
  placeSideGroup(leftBranches, -1, leftH)

  return {
    nodes,
    edges,
    width: Math.ceil(PAD_X * 2 + leftSpan + rootM.w + rightSpan),
    height: Math.ceil(totalH + PAD_Y * 2),
  }
}

function bezierPath(e: PositionedEdge): string {
  const dx = e.toX - e.fromX
  const c1x = e.fromX + dx * 0.48
  const c2x = e.toX - dx * 0.42
  return `M ${e.fromX} ${e.fromY} C ${c1x} ${e.fromY}, ${c2x} ${e.toY}, ${e.toX} ${e.toY}`
}

function escapeXml(text: string): string {
  return text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

export function buildMindmapSvgString(
  root: MindmapNode,
  collapsedIds: Set<string>,
  dark: boolean,
  mode: MindmapLayoutMode = 'balanced',
): string {
  const layout = layoutMindmap(root, collapsedIds, mode)
  const palettes = dark ? DARK_PALETTES : LIGHT_PALETTES
  const bg = dark ? '#1C1A17' : '#FBFAF6'
  const rootBg = dark ? '#EEEAE2' : '#171614'
  const rootFg = dark ? '#131210' : '#FBFAF6'
  const surfaceBg = dark ? '#24211D' : '#FFFFFF'
  const font = "Inter, 'PingFang SC', 'Microsoft YaHei', sans-serif"

  const parts: string[] = [
    `<svg xmlns="http://www.w3.org/2000/svg" width="${layout.width}" height="${layout.height}" viewBox="0 0 ${layout.width} ${layout.height}" style="background:${bg};font-family:${font}">`,
  ]

  for (const e of layout.edges) {
    const pal = palettes[Math.max(0, e.branchIndex) % palettes.length]
    const sw = e.depth === 1 ? 2.2 : e.depth === 2 ? 1.6 : 1.2
    parts.push(
      `<path d="${bezierPath(e)}" fill="none" stroke="${pal.accent}" stroke-opacity="${e.depth === 1 ? 0.65 : 0.48}" stroke-width="${sw}" stroke-linecap="round"/>`,
    )
  }

  for (const item of layout.nodes) {
    const { node, side, x, y, w, h } = item
    const pal = palettes[Math.max(0, node.branchIndex) % palettes.length]
    const label = escapeXml(node.label)
    const isLeft = side === -1
    if (node.depth === 0) {
      parts.push(`<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="12" fill="${rootBg}"/>`)
      parts.push(
        `<text x="${x + w / 2}" y="${y + h / 2 + 5}" text-anchor="middle" font-size="15" font-weight="600" fill="${rootFg}">${label}</text>`,
      )
    } else if (node.depth === 1) {
      parts.push(`<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="9" fill="${pal.soft}" stroke="${pal.border}" stroke-width="1"/>`)
      parts.push(`<rect x="${isLeft ? x + w - 3.5 : x}" y="${y + 6}" width="3.5" height="${h - 12}" rx="2" fill="${pal.accent}"/>`)
      parts.push(
        `<text x="${isLeft ? x + w - 14 : x + 14}" y="${y + h / 2 + 4.5}" text-anchor="${isLeft ? 'end' : 'start'}" font-size="13.5" font-weight="600" fill="${pal.text}">${label}</text>`,
      )
    } else if (node.depth === 2) {
      parts.push(`<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="7" fill="${surfaceBg}" stroke="${pal.border}" stroke-width="1"/>`)
      parts.push(`<circle cx="${isLeft ? x + w - 11 : x + 11}" cy="${y + h / 2}" r="2.6" fill="${pal.accent}"/>`)
      parts.push(
        `<text x="${isLeft ? x + w - 20 : x + 20}" y="${y + h / 2 + 4.2}" text-anchor="${isLeft ? 'end' : 'start'}" font-size="12.5" font-weight="500" fill="${pal.leafText}">${label}</text>`,
      )
    } else {
      parts.push(`<line x1="${x}" y1="${y + h - 2}" x2="${x + w}" y2="${y + h - 2}" stroke="${pal.border}" stroke-width="1.2"/>`)
      parts.push(
        `<text x="${isLeft ? x + w - 6 : x + 6}" y="${y + h - 8}" text-anchor="${isLeft ? 'end' : 'start'}" font-size="12" font-weight="400" fill="${pal.leafText}">${label}</text>`,
      )
    }
  }

  parts.push('</svg>')
  return parts.join('')
}

export const MindmapCanvas = forwardRef<
  MindmapCanvasHandle,
  {
    root: MindmapNode
    dark: boolean
    mode?: MindmapLayoutMode
    expanded?: boolean
    collapsedIds: Set<string>
    onToggleCollapse: (id: string) => void
  }
>(function MindmapCanvas({ root, dark, mode = 'balanced', expanded = false, collapsedIds, onToggleCollapse }, ref) {
  const layout = useMemo(() => layoutMindmap(root, collapsedIds, mode), [root, collapsedIds, mode])
  const viewportRef = useRef<HTMLDivElement | null>(null)
  const transformRef = useRef({ x: 0, y: 0, scale: 1 })
  const [transform, setTransform] = useState({ x: 0, y: 0, scale: 1 })
  const [dragging, setDragging] = useState(false)
  const dragRef = useRef<{ pointerId: number; lastX: number; lastY: number; moved: boolean } | null>(null)
  const suppressNodeClick = useRef(false)
  const lastSizeRef = useRef<{ w: number; h: number }>({ w: 0, h: 0 })

  const applyTransform = useCallback((next: { x: number; y: number; scale: number }) => {
    const cur = transformRef.current
    if (cur.x === next.x && cur.y === next.y && Math.abs(cur.scale - next.scale) < 1e-4) {
      return
    }
    transformRef.current = next
    setTransform(next)
  }, [])

  const fitView = useCallback(() => {
    const el = viewportRef.current
    if (!el) return
    if (el.clientWidth > 0 && el.clientHeight > 0) {
      lastSizeRef.current = { w: el.clientWidth, h: el.clientHeight }
    }
    const vw = el.clientWidth || 720
    const vh = el.clientHeight || 440
    const pad = 20
    const scale = clampScale(Math.min(1.02, (vw - pad * 2) / layout.width, (vh - pad * 2) / layout.height))
    const x = Math.round((vw - layout.width * scale) / 2)
    const y = Math.round((vh - layout.height * scale) / 2)
    applyTransform({ x, y, scale })
  }, [applyTransform, layout.height, layout.width])

  const zoomAt = useCallback(
    (nextScale: number, cx: number, cy: number) => {
      const cur = transformRef.current
      const clamped = clampScale(nextScale)
      const ratio = clamped / cur.scale
      applyTransform({
        x: cx - (cx - cur.x) * ratio,
        y: cy - (cy - cur.y) * ratio,
        scale: clamped,
      })
    },
    [applyTransform],
  )

  useImperativeHandle(
    ref,
    () => ({
      zoomBy: (factor: number) => {
        const el = viewportRef.current
        if (!el) return
        zoomAt(transformRef.current.scale * factor, el.clientWidth / 2, el.clientHeight / 2)
      },
      fitView,
    }),
    [fitView, zoomAt],
  )

  useLayoutEffect(() => {
    fitView()
  }, [fitView, expanded])

  useEffect(() => {
    const el = viewportRef.current
    if (!el || typeof ResizeObserver === 'undefined') return
    lastSizeRef.current = { w: el.clientWidth, h: el.clientHeight }
    const obs = new ResizeObserver(() => {
      const w = el.clientWidth
      const h = el.clientHeight
      if (w <= 0 || h <= 0) return
      const prev = lastSizeRef.current
      if (Math.abs(w - prev.w) < 2 && Math.abs(h - prev.h) < 2) return
      lastSizeRef.current = { w, h }
      fitView()
    })
    obs.observe(el)
    return () => obs.disconnect()
  }, [fitView])

  useEffect(() => {
    const el = viewportRef.current
    if (!el) return
    const onWheel = (event: globalThis.WheelEvent) => {
      event.preventDefault()
      const rect = el.getBoundingClientRect()
      const factor = event.deltaY < 0 ? 1.12 : 1 / 1.12
      zoomAt(transformRef.current.scale * factor, event.clientX - rect.left, event.clientY - rect.top)
    }
    el.addEventListener('wheel', onWheel, { passive: false })
    return () => el.removeEventListener('wheel', onWheel)
  }, [zoomAt])

  // Prevent browser middle-click auto-scroll circle inside the mindmap viewport.
  const onMouseDown = (e: MouseEvent<HTMLDivElement>) => {
    if (e.button === 1) e.preventDefault()
  }

  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    // Support middle-button pan anywhere (even over nodes) OR left-button drag anywhere.
    if (e.button !== 0 && e.button !== 1) return
    if (e.button === 1) e.preventDefault()
    e.currentTarget.setPointerCapture(e.pointerId)
    dragRef.current = { pointerId: e.pointerId, lastX: e.clientX, lastY: e.clientY, moved: false }
    if (e.button === 1) setDragging(true)
  }

  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    const d = dragRef.current
    if (!d || d.pointerId !== e.pointerId) return
    const dx = e.clientX - d.lastX
    const dy = e.clientY - d.lastY
    if (!d.moved && Math.hypot(dx, dy) < 4) return
    d.moved = true
    setDragging(true)
    d.lastX = e.clientX
    d.lastY = e.clientY
    const cur = transformRef.current
    applyTransform({ ...cur, x: cur.x + dx, y: cur.y + dy })
  }

  const onPointerUp = (e: PointerEvent<HTMLDivElement>) => {
    const d = dragRef.current
    if (!d || d.pointerId !== e.pointerId) return
    if (d.moved) {
      suppressNodeClick.current = true
      window.setTimeout(() => {
        suppressNodeClick.current = false
      }, 0)
    }
    dragRef.current = null
    setDragging(false)
    if (e.currentTarget.hasPointerCapture(e.pointerId)) {
      e.currentTarget.releasePointerCapture(e.pointerId)
    }
  }

  const palettes = dark ? DARK_PALETTES : LIGHT_PALETTES
  const rootBg = dark ? '#EEEAE2' : '#171614'
  const rootFg = dark ? '#131210' : '#FBFAF6'
  const surfaceBg = dark ? '#24211D' : '#FFFFFF'

  return (
    <div
      ref={viewportRef}
      className={s.viewport}
      data-expanded={expanded || undefined}
      data-dragging={dragging || undefined}
      onMouseDown={onMouseDown}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerUp}
    >
      <svg
        className={s.svg}
        role="img"
        aria-label={`思维导图：${root.label}`}
      >
        <g transform={`translate(${transform.x}, ${transform.y}) scale(${transform.scale})`}>
          <g>
            {layout.edges.map(edge => {
              const pal = palettes[Math.max(0, edge.branchIndex) % palettes.length]
              const sw = edge.depth === 1 ? 2.2 : edge.depth === 2 ? 1.6 : 1.25
              return (
                <path
                  key={edge.id}
                  d={bezierPath(edge)}
                  fill="none"
                  stroke={pal.accent}
                  strokeOpacity={edge.depth === 1 ? 0.65 : 0.45}
                  strokeWidth={sw}
                  strokeLinecap="round"
                />
              )
            })}
          </g>
          <g>
            {layout.nodes.map(item => {
              const { node, side, x, y, w, h, collapsed, hiddenCount } = item
              const pal = palettes[Math.max(0, node.branchIndex) % palettes.length]
              const hasChildren = node.children.length > 0 && node.depth > 0
              const isLeft = side === -1
              const toggleX = isLeft ? x - 9 : x + w + 9
              const toggleY = node.depth >= 3 ? y + h - 2 : y + h / 2
              return (
                <g
                  key={node.id}
                  className={s.nodeGroup}
                  data-collapsible={hasChildren || undefined}
                  onClick={() => {
                    if (suppressNodeClick.current) return
                    if (hasChildren) onToggleCollapse(node.id)
                  }}
                >
                  {node.depth === 0 ? (
                    <>
                      <rect className={s.nodeBox} x={x} y={y} width={w} height={h} rx={12} fill={rootBg} />
                      <text
                        x={x + w / 2}
                        y={y + h / 2 + 5}
                        textAnchor="middle"
                        fontSize={15}
                        fontWeight={600}
                        fill={rootFg}
                        style={{ fontFamily: 'var(--mx-font-serif)' }}
                      >
                        {node.label}
                      </text>
                    </>
                  ) : node.depth === 1 ? (
                    <>
                      <rect
                        className={s.nodeBox}
                        x={x}
                        y={y}
                        width={w}
                        height={h}
                        rx={9}
                        fill={pal.soft}
                        stroke={pal.border}
                        strokeWidth={1}
                      />
                      <rect
                        x={isLeft ? x + w - 3.5 : x}
                        y={y + 6}
                        width={3.5}
                        height={h - 12}
                        rx={2}
                        fill={pal.accent}
                      />
                      <text
                        x={isLeft ? x + w - 14 : x + 14}
                        y={y + h / 2 + 4.5}
                        textAnchor={isLeft ? 'end' : 'start'}
                        fontSize={13.5}
                        fontWeight={600}
                        fill={pal.text}
                      >
                        {node.label}
                      </text>
                    </>
                  ) : node.depth === 2 ? (
                    <>
                      <rect
                        className={s.nodeBox}
                        x={x}
                        y={y}
                        width={w}
                        height={h}
                        rx={7}
                        fill={surfaceBg}
                        stroke={pal.border}
                        strokeWidth={1}
                      />
                      <circle cx={isLeft ? x + w - 11 : x + 11} cy={y + h / 2} r={2.6} fill={pal.accent} />
                      <text
                        x={isLeft ? x + w - 20 : x + 20}
                        y={y + h / 2 + 4.2}
                        textAnchor={isLeft ? 'end' : 'start'}
                        fontSize={12.5}
                        fontWeight={500}
                        fill={pal.leafText}
                      >
                        {node.label}
                      </text>
                    </>
                  ) : (
                    <>
                      <line
                        x1={x}
                        y1={y + h - 2}
                        x2={x + w}
                        y2={y + h - 2}
                        stroke={pal.border}
                        strokeWidth={1.25}
                      />
                      <text
                        x={isLeft ? x + w - 6 : x + 6}
                        y={y + h - 8}
                        textAnchor={isLeft ? 'end' : 'start'}
                        fontSize={12}
                        fontWeight={400}
                        fill={pal.leafText}
                      >
                        {node.label}
                      </text>
                    </>
                  )}

                  {hasChildren && (
                    <g transform={`translate(${toggleX}, ${toggleY})`}>
                      <circle
                        className={s.toggleCircle}
                        r={8}
                        fill={collapsed ? pal.accent : surfaceBg}
                        stroke={pal.accent}
                        strokeWidth={1.2}
                      />
                      <text
                        x={0}
                        y={3.2}
                        textAnchor="middle"
                        fontSize={collapsed ? 9 : 11}
                        fontWeight={600}
                        fill={collapsed ? '#FFFFFF' : pal.accent}
                      >
                        {collapsed ? `+${hiddenCount}` : '−'}
                      </text>
                    </g>
                  )}
                </g>
              )
            })}
          </g>
        </g>
      </svg>
      <span className={s.hint}>滚轮缩放 · 拖拽/中键平移 · {Math.round(transform.scale * 100)}%</span>
    </div>
  )
})
