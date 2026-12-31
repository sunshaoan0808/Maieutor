import { describe, expect, it } from 'vitest'
import type { RoadmapStage, RoadmapNode } from '../../services/learningRoadmapApi'
import {
  COMPACT_MAP_STEP_Y,
  COMPACT_STAGE_GAP,
  COMPACT_STAGE_HEADER_PAD,
  MAP_STEP_Y,
  MAP_WIDTH,
  connectedMapNodes,
  layoutRoadmap,
  pathBetween,
  prerequisitePathBetween,
} from './roadmapMapModel'

const node = (key: string, status: RoadmapNode['status'], requires: string[] = []) => ({
  key, title: key, status, status_label: status,
  confirmed_prerequisites: requires, suggested_prerequisites: [],
  review_due: false, blocked: false, required: true,
}) as unknown as RoadmapNode

const stages: RoadmapStage[] = [
  { key:'s1',title:'工具基础',objective:'工具调用',exit_criteria:'测试',status:'learning',
    nodes:[node('tool','mastered'),node('schema','learning')] },
  { key:'s2',title:'状态管理',objective:'状态',exit_criteria:'测试',status:'not_started',
    nodes:[node('checkpoint','not_started',['tool'])] },
]

describe('actual draggable learning map layout', () => {
  it('flattens all stages into one continuous path with no accordion', () => {
    const layout = layoutRoadmap(stages)
    expect(layout.points.map(p => p.key)).toEqual(['tool','schema','checkpoint'])
    expect(layout.points.map(p => p.stage.title)).toEqual(['工具基础','工具基础','状态管理'])
    expect(layout.bands.map(b => b.count)).toEqual([2,1])
    expect(layout.points.every((p,i) => i === 0 || p.y > layout.points[i-1].y)).toBe(true)
    expect(new Set(layout.points.map(p => p.x)).size).toBeGreaterThan(1)
  })
  it('distinguishes recommended study sequence from confirmed prerequisite relationships', () => {
    const layout = layoutRoadmap(stages)
    expect(layout.edges.filter(e => e.type === 'sequence')).toHaveLength(2)
    expect(layout.edges.filter(e => e.type === 'prerequisite')).toEqual([
      {from:'tool',to:'checkpoint',type:'prerequisite'},
    ])
    expect(connectedMapNodes(layout, 'checkpoint')).toEqual(new Set(['checkpoint','tool']))
    expect(connectedMapNodes(layout, 'schema')).toEqual(new Set(['schema']))
    expect(pathBetween(layout.points[0],layout.points[1])).toMatch(/^M /)
  })
  it('positions are deterministic and never use mastery state to infer order', () => {
    const a = layoutRoadmap(stages)
    const b = layoutRoadmap([{...stages[0],nodes:stages[0].nodes.map(n=>({...n,status:'mastered' as const}))},stages[1]])
    expect(a.points.map(p=>[p.key,p.x,p.y])).toEqual(b.points.map(p=>[p.key,p.x,p.y]))
  })
  it('ignores invalid or duplicate dependency refs rather than inventing edges', () => {
    const copy = stages.map(s=>({...s,nodes:s.nodes.map(n=>({...n}))}))
    copy[1].nodes[0].confirmed_prerequisites=['tool','tool','missing','checkpoint']
    const edges=layoutRoadmap(copy).edges.filter(e=>e.type==='prerequisite')
    expect(edges).toHaveLength(1)
  })
  it('centers all nodes and aligns SVG connector paths along a single column in compact mode', () => {
    const compact = layoutRoadmap(stages, { compact: true })
    const centerX = Math.round(MAP_WIDTH / 2)
    expect(compact.points.every(p => p.x === centerX)).toBe(true)
    const seqPath = pathBetween(compact.points[0], compact.points[1])
    expect(seqPath).toContain(`M ${centerX} ${compact.points[0].y}`)
    expect(seqPath).toContain(`, ${centerX} ${compact.points[1].y}`)
    const prereqPath = prerequisitePathBetween(compact.points[0], compact.points[2])
    expect(prereqPath).toMatch(new RegExp(`^M ${centerX} ${compact.points[0].y} C `))
    expect(prereqPath).toMatch(new RegExp(`, ${centerX} ${compact.points[2].y}$`))
  })
  it('expands compact stage header, node vertical spacing, and inter-stage gap so mobile headers never overlap cards', () => {
    const desktop = layoutRoadmap(stages)
    const compact = layoutRoadmap(stages, { compact: true })

    const desktopHeaderOffset = desktop.points[0].y - desktop.bands[0].y
    const compactHeaderOffset = compact.points[0].y - compact.bands[0].y
    expect(compactHeaderOffset).toBe(COMPACT_STAGE_HEADER_PAD)
    expect(compactHeaderOffset).toBeGreaterThanOrEqual(118)
    expect(compactHeaderOffset).toBeGreaterThan(desktopHeaderOffset)
    // First waypoint card renders at top = point.y - 40; leave >= 88px below band top for 2-line wrapped mobile stage headers.
    expect(compactHeaderOffset - 40).toBeGreaterThanOrEqual(88)

    const desktopStepY = desktop.points[1].y - desktop.points[0].y
    const compactStepY = compact.points[1].y - compact.points[0].y
    expect(desktopStepY).toBe(MAP_STEP_Y)
    expect(compactStepY).toBe(COMPACT_MAP_STEP_Y)
    expect(compactStepY).toBeGreaterThan(desktopStepY)

    const desktopGap = desktop.bands[1].y - (desktop.bands[0].y + desktop.bands[0].height)
    const compactGap = compact.bands[1].y - (compact.bands[0].y + compact.bands[0].height)
    expect(compactGap).toBe(COMPACT_STAGE_GAP)
    expect(compactGap).toBeGreaterThan(desktopGap)
  })
})
