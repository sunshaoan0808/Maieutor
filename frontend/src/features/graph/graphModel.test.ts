import { describe, expect, it } from 'vitest'
import type { GraphEdge, GraphNode } from '../../services/graphApi'
import { graphQueryString } from '../../services/graphApi'
import {
  DEFAULT_FILTERS,
  canConfirmEdge,
  coachAsk,
  graphSummary,
  isSparse,
  linkSummary,
  materialSlots,
  nodeLevel,
  nodeMaterialSlot,
  nodeRadius,
  parsePrefs,
  relationRequest,
  relationsOf,
  searchNodes,
  visibleGraph,
} from './graphModel'

function node(p: Partial<GraphNode> & { id: number }): GraphNode {
  return {
    name: `概念${p.id}`,
    description: null,
    mastery: 0,
    mastery_source: 'user_concept_state',
    has_evidence: true,
    confidence: 0.5,
    forgetting_risk: 0.3,
    review_status: 'confirmed',
    source: 'extract',
    link_counts: {},
    degree: 0,
    material_ids: [],
    hops: null,
    ...p,
  }
}

function edge(p: Partial<GraphEdge> & { id: number; from: number; to: number }): GraphEdge {
  return { type: 'prerequisite_of', confidence: 0.7, review_status: 'confirmed', source: 'extract', ...p }
}

describe('node encoding', () => {
  it('grows with structure but is capped', () => {
    expect(nodeRadius(node({ id: 1 }))).toBe(5)
    const hub = node({ id: 2, degree: 30, link_counts: { note: 40 } })
    expect(nodeRadius(hub)).toBe(16)
    expect(nodeRadius(node({ id: 3, degree: 4 }))).toBeGreaterThan(nodeRadius(node({ id: 4, degree: 1 })))
  })

  it('reserves level 0 for concepts without learning evidence', () => {
    expect(nodeLevel(node({ id: 1, mastery: 90, has_evidence: false }))).toBe(0)
    expect(nodeLevel(node({ id: 2, mastery: 90 }))).toBe(5)
    expect(nodeLevel(node({ id: 3, mastery: 10 }))).toBe(1)
  })

  it('gives the three largest materials a colour and keeps it per material', () => {
    const slots = materialSlots([
      { id: 7, title: 'c', concept_count: 3 },
      { id: 5, title: 'a', concept_count: 9 },
      { id: 6, title: 'b', concept_count: 9 },
      { id: 8, title: 'd', concept_count: 1 },
    ])
    expect([...slots.entries()]).toEqual([
      [5, 0],
      [6, 1],
      [7, 2],
    ])
    expect(nodeMaterialSlot(node({ id: 1, material_ids: [8, 7, 6] }), slots)).toBe(1)
    expect(nodeMaterialSlot(node({ id: 2, material_ids: [8] }), slots)).toBeNull()
  })
})

describe('visibleGraph', () => {
  const nodes = [
    node({ id: 1 }),
    node({ id: 2, review_status: 'pending' }),
    node({ id: 3 }),
    node({ id: 4 }), // orphan
  ]
  const edges = [
    edge({ id: 10, from: 1, to: 2 }),
    edge({ id: 11, from: 1, to: 3, type: 'related_to', review_status: 'pending' }),
    edge({ id: 12, from: 3, to: 1, type: 'part_of' }),
  ]

  it('shows everything by default', () => {
    const v = visibleGraph(nodes, edges, DEFAULT_FILTERS)
    expect(v.nodes.map(n => n.id)).toEqual([1, 2, 3, 4])
    expect(v.edges.map(e => e.id)).toEqual([10, 11, 12])
  })

  it('hides pending concepts and relations, orphans and edge groups on request', () => {
    const v = visibleGraph(nodes, edges, { showPending: false, showOrphans: false, edgeGroups: ['prerequisite', 'related'] })
    expect(v.edges).toEqual([])
    expect(v.nodes).toEqual([])
  })

  it('scopes to one material without losing the kept concept', () => {
    const scoped = [node({ id: 1, material_ids: [9] }), node({ id: 2, material_ids: [9, 4] }), node({ id: 3 })]
    const v = visibleGraph(scoped, [edge({ id: 1, from: 1, to: 2 }), edge({ id: 2, from: 2, to: 3 })], DEFAULT_FILTERS, new Set([3]), 9)
    expect(v.nodes.map(n => n.id)).toEqual([1, 2, 3])
    expect(visibleGraph(scoped, [], DEFAULT_FILTERS, new Set(), 4).nodes.map(n => n.id)).toEqual([2])
  })

  it('never hides the concepts it is told to keep', () => {
    const v = visibleGraph(nodes, edges, { showPending: false, showOrphans: false, edgeGroups: [] }, new Set([2, 4]))
    expect(v.nodes.map(n => n.id)).toEqual([2, 4])
  })

  it('summarises the whole graph and flags a sparse one', () => {
    expect(graphSummary(nodes, edges)).toEqual({ concepts: 4, relations: 3, pendingConcepts: 1, pendingRelations: 1, orphans: 1 })
    const loose = Array.from({ length: 10 }, (_, i) => node({ id: i + 1 }))
    expect(isSparse(graphSummary(loose, [edge({ id: 1, from: 1, to: 2 })]))).toBe(true)
    expect(isSparse(graphSummary(nodes, edges))).toBe(false)
  })
})

describe('relationsOf', () => {
  const nodes = [node({ id: 1, name: '贝叶斯定理' }), node({ id: 2, name: '条件概率' }), node({ id: 3, name: '朴素贝叶斯' }), node({ id: 4, name: '全概率公式' }), node({ id: 5, name: '概率论' })]
  const edges = [
    edge({ id: 1, from: 2, to: 1 }),
    edge({ id: 2, from: 1, to: 3, review_status: 'pending' }),
    edge({ id: 3, from: 4, to: 1, type: 'related_to' }),
    edge({ id: 4, from: 1, to: 5, type: 'part_of' }),
    edge({ id: 5, from: 2, to: 3 }),
  ]

  it('reads each relation from the chosen concept’s point of view', () => {
    const r = relationsOf(1, nodes, edges)
    expect(r.prerequisites.map(x => [x.other.name, x.role])).toEqual([['条件概率', '先修']])
    expect(r.unlocks.map(x => [x.other.name, x.role])).toEqual([['朴素贝叶斯', '后续']])
    expect(r.related.map(x => x.other.name)).toEqual(['全概率公式'])
    expect(r.structure.map(x => [x.other.name, x.role])).toEqual([['概率论', '所属整体']])
  })

  it('builds the coach hand-off from the graph neighbourhood', () => {
    const ask = coachAsk(nodes[0], relationsOf(1, nodes, edges))
    expect(ask).toContain('「贝叶斯定理」')
    expect(ask).toContain('它的先修是「条件概率」')
    expect(ask).toContain('学完它可以继续学「朴素贝叶斯」')
  })

  it('only confirms relations between confirmed concepts', () => {
    const byId = new Map([node({ id: 1 }), node({ id: 2, review_status: 'pending' })].map(n => [n.id, n]))
    expect(canConfirmEdge(edge({ id: 1, from: 1, to: 2 }), byId)).toBe(false)
    byId.set(2, node({ id: 2 }))
    expect(canConfirmEdge(edge({ id: 1, from: 1, to: 2 }), byId)).toBe(true)
  })

  it('maps the panel choices onto edge direction', () => {
    expect(relationRequest('requires', 1, 2)).toEqual({ from_concept_id: 2, to_concept_id: 1, edge_type: 'prerequisite_of' })
    expect(relationRequest('unlocks', 1, 2)).toEqual({ from_concept_id: 1, to_concept_id: 2, edge_type: 'prerequisite_of' })
    expect(relationRequest('related', 1, 2)).toEqual({ from_concept_id: 1, to_concept_id: 2, edge_type: 'related_to' })
  })
})

describe('search, links and prefs', () => {
  it('ranks prefix matches first, then the better-connected concept', () => {
    const nodes = [node({ id: 1, name: '朴素贝叶斯' }), node({ id: 2, name: '贝叶斯定理', degree: 1 }), node({ id: 3, name: '贝叶斯网络', degree: 5 })]
    expect(searchNodes(nodes, '贝叶斯').map(n => n.id)).toEqual([3, 2, 1])
    expect(searchNodes(nodes, '  ')).toEqual([])
  })

  it('lists linked material in a fixed order and skips empty kinds', () => {
    expect(linkSummary(node({ id: 1, link_counts: { chapter: 1, note: 3, anki_card: 0 } }))).toEqual([
      { key: 'note', label: '笔记', count: 3 },
      { key: 'chapter', label: '章节', count: 1 },
    ])
  })

  it('falls back to defaults for missing or broken stored preferences', () => {
    expect(parsePrefs(null).colorMode).toBe('mastery')
    expect(parsePrefs('{nope').filters).toEqual(DEFAULT_FILTERS)
    const p = parsePrefs(JSON.stringify({ colorMode: 'material', filters: { showOrphans: false, edgeGroups: ['related', 'bogus'] } }))
    expect(p).toEqual({ colorMode: 'material', filters: { showPending: true, showOrphans: false, edgeGroups: ['related'] } })
  })

  it('builds the graph query for global, local and material views', () => {
    expect(graphQueryString()).toBe('limit=600')
    expect(graphQueryString({ focusId: 12, depth: 2, materialId: 3 })).toBe('limit=600&focus_id=12&depth=2&material_id=3')
  })
})
