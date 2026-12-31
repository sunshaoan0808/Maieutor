import type { RoadmapNode, RoadmapStage } from '../../services/learningRoadmapApi'

export const MAP_WIDTH = 700
export const MAP_STEP_Y = 132
export const MAP_TOP = 100
const STAGE_HEADER_PAD = 96
const STAGE_BOTTOM_PAD = 68
const STAGE_GAP = 32
export const COMPACT_STAGE_HEADER_PAD = 128
export const COMPACT_MAP_STEP_Y = 142
export const COMPACT_STAGE_BOTTOM_PAD = 76
export const COMPACT_STAGE_GAP = 40

export interface MapPoint {
  key: string
  node: RoadmapNode
  stage: RoadmapStage
  stageIndex: number
  globalIndex: number
  x: number
  y: number
}
export type MapBandTerritory = 'mastered' | 'active' | 'fog'
export interface MapBand {
  key: string
  title: string
  index: number
  y: number
  height: number
  count: number
  masteredCount: number
  activeCount: number
  territory: MapBandTerritory
  firstNodeKey: string
  outerContour: string
  innerContour: string
}
export interface MapEdge {
  from: string
  to: string
  type: 'sequence' | 'prerequisite'
}
export interface RoadmapMapLayout {
  points: MapPoint[]
  bands: MapBand[]
  edges: MapEdge[]
  width: number
  height: number
}
export interface NodeDimensionSlot {
  key: string
  label: string
  proven: boolean
}

function curveX(index: number): number {
  return Math.round(MAP_WIDTH / 2 + 138 * Math.sin(index * 1.15 - 1.05))
}

export interface RoadmapLayoutOptions {
  /** Single-column centered X coordinates for narrow viewports (<= 700px). */
  compact?: boolean
}

/** Deterministic organic contour polygon path around a stage band. */
function buildContourPath(y: number, height: number, insetX: number, insetY: number, seed: number): string {
  const left = 20 + insetX
  const right = MAP_WIDTH - 20 - insetX
  const top = y + insetY
  const bottom = y + height - insetY
  const midX = (left + right) / 2
  const midY = (top + bottom) / 2
  const w1 = Math.sin(seed * 2.1 + 0.5) * 10
  const w2 = Math.cos(seed * 1.7 + 1.2) * 9
  const w3 = Math.sin(seed * 2.7 + 2.0) * 10
  const r = 30

  return [
    `M ${(left + r).toFixed(1)} ${(top + w1 * 0.25).toFixed(1)}`,
    `Q ${midX.toFixed(1)} ${(top - 7 + w2 * 0.35).toFixed(1)}, ${(right - r).toFixed(1)} ${(top - w1 * 0.2).toFixed(1)}`,
    `Q ${(right + 8 + w3 * 0.25).toFixed(1)} ${(top + 14).toFixed(1)}, ${(right + w2 * 0.3).toFixed(1)} ${midY.toFixed(1)}`,
    `Q ${(right + 7 - w1 * 0.25).toFixed(1)} ${(bottom - 14).toFixed(1)}, ${(right - r).toFixed(1)} ${(bottom + w2 * 0.2).toFixed(1)}`,
    `Q ${midX.toFixed(1)} ${(bottom + 7 - w3 * 0.3).toFixed(1)}, ${(left + r).toFixed(1)} ${(bottom - w1 * 0.2).toFixed(1)}`,
    `Q ${(left - 8 - w2 * 0.25).toFixed(1)} ${(bottom - 14).toFixed(1)}, ${(left - w3 * 0.3).toFixed(1)} ${midY.toFixed(1)}`,
    `Q ${(left - 7 + w1 * 0.25).toFixed(1)} ${(top + 14).toFixed(1)}, ${(left + r).toFixed(1)} ${(top + w1 * 0.25).toFixed(1)}`,
    'Z',
  ].join(' ')
}

export function layoutRoadmap(stages: RoadmapStage[], options?: RoadmapLayoutOptions): RoadmapMapLayout {
  const compact = options?.compact === true
  const centerX = Math.round(MAP_WIDTH / 2)
  const stageHeaderPad = compact ? COMPACT_STAGE_HEADER_PAD : STAGE_HEADER_PAD
  const stepY = compact ? COMPACT_MAP_STEP_Y : MAP_STEP_Y
  const stageBottomPad = compact ? COMPACT_STAGE_BOTTOM_PAD : STAGE_BOTTOM_PAD
  const stageGap = compact ? COMPACT_STAGE_GAP : STAGE_GAP
  const points: MapPoint[] = []
  const bands: MapBand[] = []
  let cursorY = 20

  for (let stageIndex = 0; stageIndex < stages.length; stageIndex++) {
    const stage = stages[stageIndex]
    const beginning = points.length
    const bandY = cursorY
    for (let localIndex = 0; localIndex < stage.nodes.length; localIndex++) {
      const node = stage.nodes[localIndex]
      const globalIndex = points.length
      points.push({
        key: node.key,
        node,
        stage,
        stageIndex,
        globalIndex,
        x: compact ? centerX : curveX(globalIndex),
        y: bandY + stageHeaderPad + localIndex * stepY,
      })
    }
    const count = points.length - beginning
    if (count > 0) {
      const bandHeight = stageHeaderPad + (count - 1) * stepY + stageBottomPad
      const masteredCount = stage.nodes.filter(n => n.status === 'mastered').length
      const activeCount = stage.nodes.filter(n => n.status === 'learning' || n.status === 'needs_validation').length
      const territory: MapBandTerritory =
        masteredCount > 0 && masteredCount >= count
          ? 'mastered'
          : masteredCount > 0 || activeCount > 0
            ? 'active'
            : 'fog'
      bands.push({
        key: stage.key,
        title: stage.title,
        index: stageIndex,
        y: bandY,
        height: bandHeight,
        count: stage.nodes.length,
        masteredCount,
        activeCount,
        territory,
        firstNodeKey: stage.nodes[0].key,
        outerContour: buildContourPath(bandY, bandHeight, 0, 2, stageIndex + 1),
        innerContour: buildContourPath(bandY, bandHeight, 14, 10, stageIndex + 3.4),
      })
      cursorY = bandY + bandHeight + stageGap
    }
  }

  const keys = new Set(points.map(point => point.key))
  const edges: MapEdge[] = []
  for (let i = 1; i < points.length; i++) {
    // Recommended order is not a prerequisite edge.
    edges.push({ from: points[i - 1].key, to: points[i].key, type: 'sequence' })
  }
  const seen = new Set<string>()
  for (const point of points) {
    for (const prerequisite of point.node.confirmed_prerequisites ?? []) {
      if (prerequisite === point.key || !keys.has(prerequisite)) continue
      const edgeKey = prerequisite + ':' + point.key
      if (!seen.has(edgeKey)) {
        edges.push({ from: prerequisite, to: point.key, type: 'prerequisite' })
        seen.add(edgeKey)
      }
    }
  }
  const height = Math.max(360, cursorY + 24)
  return { points, bands, edges, width: MAP_WIDTH, height }
}

export function pathBetween(a: { x: number; y: number }, b: { x: number; y: number }): string {
  const dy = b.y - a.y
  return 'M ' + a.x + ' ' + a.y + ' C ' + a.x + ' ' + (a.y + dy * 0.52) + ', ' +
    b.x + ' ' + (b.y - dy * 0.52) + ', ' + b.x + ' ' + b.y
}

export function prerequisitePathBetween(a: { x: number; y: number }, b: { x: number; y: number }): string {
  const dy = b.y - a.y
  const side = a.x + b.x > MAP_WIDTH ? -1 : 1
  const bow = Math.min(115, Math.max(46, Math.abs(dy) * 0.22)) * side
  const c1x = Math.round(a.x + bow)
  const c2x = Math.round(b.x + bow)
  return `M ${a.x} ${a.y} C ${c1x} ${Math.round(a.y + dy * 0.35)}, ${c2x} ${Math.round(b.y - dy * 0.35)}, ${b.x} ${b.y}`
}

export function connectedMapNodes(layout: RoadmapMapLayout, selected: string | null) {
  if (!selected) return new Set<string>()
  const set = new Set([selected])
  for (const edge of layout.edges) {
    if (edge.type !== 'prerequisite') continue
    if (edge.to === selected) set.add(edge.from)
    if (edge.from === selected) set.add(edge.to)
  }
  return set
}

const FALLBACK_DIMENSIONS = ['需求与设计', '原理解释', '读代码', '排错与验证', '独立实现']

export function extractNodeDimensions(node: RoadmapNode): NodeDimensionSlot[] {
  const entries = node.dimensions ? Object.entries(node.dimensions) : []
  if (entries.length > 0) {
    return entries.slice(0, 5).map(([key, value]) => ({
      key,
      label: value.label,
      proven: value.direct_count > 0,
    }))
  }
  const filled = node.status === 'mastered' ? 5 : 0
  return FALLBACK_DIMENSIONS.map((label, i) => ({
    key: `dim-${i}`,
    label,
    proven: i < filled,
  }))
}
