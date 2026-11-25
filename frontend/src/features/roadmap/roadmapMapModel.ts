import type { RoadmapNode, RoadmapStage } from '../../services/learningRoadmapApi'

export const MAP_WIDTH = 880
export const MAP_STEP_Y = 178
export const MAP_TOP = 146

export interface MapPoint {
  key: string
  node: RoadmapNode
  stage: RoadmapStage
  stageIndex: number
  globalIndex: number
  x: number
  y: number
}
export interface MapBand {
  key: string
  title: string
  index: number
  y: number
  height: number
  count: number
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
function curveX(index: number): number {
  return Math.round(MAP_WIDTH / 2 + 226 * Math.sin(index * 1.02 - 1.12))
}
export function layoutRoadmap(stages: RoadmapStage[]): RoadmapMapLayout {
  const points: MapPoint[] = []
  const bands: MapBand[] = []
  for (let stageIndex = 0; stageIndex < stages.length; stageIndex++) {
    const stage = stages[stageIndex]
    const beginning = points.length
    for (const node of stage.nodes) {
      const globalIndex = points.length
      points.push({
        key: node.key, node, stage, stageIndex, globalIndex,
        x: curveX(globalIndex), y: MAP_TOP + globalIndex * MAP_STEP_Y,
      })
    }
    if (points.length > beginning) {
      bands.push({
        key: stage.key, title: stage.title, index: stageIndex,
        y: Math.max(20, MAP_TOP + beginning * MAP_STEP_Y - 112),
        height: (points.length - beginning) * MAP_STEP_Y + 55,
        count: stage.nodes.length,
      })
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
  const height = MAP_TOP + Math.max(1, points.length) * MAP_STEP_Y + 125
  return { points, bands, edges, width: MAP_WIDTH, height }
}
export function pathBetween(a: {x: number; y: number}, b: {x: number; y: number}): string {
  const dy = b.y - a.y
  return 'M ' + a.x + ' ' + a.y + ' C ' + a.x + ' ' + (a.y + dy * .5) + ', ' +
    b.x + ' ' + (b.y - dy * .5) + ', ' + b.x + ' ' + b.y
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
