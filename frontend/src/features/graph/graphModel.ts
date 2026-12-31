import type { EdgeType, GraphEdge, GraphMaterial, GraphNode } from '../../services/graphApi'
import { levelOf, type Level } from '../mastery/masteryModel'

/*
 * View model for 知识图谱. Pure functions only: what is visible, how big and
 * which colour slot a concept gets, how relations read from one concept's
 * point of view, and what the coach should be asked. The canvas and panels
 * stay thin on top of this.
 */

/* ---------------- Relations ---------------- */

export type EdgeGroup = 'prerequisite' | 'related' | 'structure'

interface EdgeMeta {
  label: string
  directed: boolean
  group: EdgeGroup
  /** How the other end reads from this concept: [this → other, other → this]. */
  roles: [string, string]
}

export const EDGE_META: Record<EdgeType, EdgeMeta> = {
  prerequisite_of: { label: '前置知识', directed: true, group: 'prerequisite', roles: ['后续', '前置'] },
  part_of: { label: '组成', directed: true, group: 'structure', roles: ['所属整体', '组成部分'] },
  example_of: { label: '例子', directed: true, group: 'structure', roles: ['所属概念', '例子'] },
  related_to: { label: '相关', directed: false, group: 'related', roles: ['相关', '相关'] },
  contradicts: { label: '冲突', directed: false, group: 'related', roles: ['冲突', '冲突'] },
}

export const EDGE_GROUP_LABEL: Record<EdgeGroup, string> = {
  prerequisite: '前置关系',
  related: '相关与冲突',
  structure: '组成与例子',
}

export function edgeMeta(type: string): EdgeMeta {
  return EDGE_META[type as EdgeType] ?? { label: type, directed: true, group: 'structure', roles: [type, type] }
}

/* ---------------- Node size & colour ---------------- */

export function linkTotal(node: GraphNode): number {
  return Object.values(node.link_counts ?? {}).reduce((sum, n) => sum + n, 0)
}

/** How much structure hangs off a concept: its relations plus everything linked to it. */
export function nodeWeight(node: GraphNode): number {
  return node.degree + linkTotal(node)
}

/** World-space radius. Area grows with weight, capped so hubs don't swallow the view. */
export function nodeRadius(node: GraphNode): number {
  return 5 + Math.min(11, Math.sqrt(nodeWeight(node)) * 2.1)
}

/** 0 = no learning evidence yet (drawn hollow); 1–5 shaky → solid. */
export function nodeLevel(node: GraphNode): Level {
  return levelOf(node.mastery, node.has_evidence)
}

export type ColorMode = 'mastery' | 'material'

/** Categorical colours are capped: dense scatter can only keep three hues apart. */
export const MATERIAL_SLOTS = 3

/** The largest materials get a colour slot; everything else is “其他”. Stable by entity, not by view. */
export function materialSlots(materials: GraphMaterial[]): Map<number, number> {
  const ranked = materials.slice().sort((a, b) => b.concept_count - a.concept_count || a.id - b.id)
  return new Map(ranked.slice(0, MATERIAL_SLOTS).map((m, i) => [m.id, i]))
}

export function nodeMaterialSlot(node: GraphNode, slots: Map<number, number>): number | null {
  let best: number | null = null
  for (const id of node.material_ids) {
    const slot = slots.get(id)
    if (slot !== undefined && (best === null || slot < best)) best = slot
  }
  return best
}

/* ---------------- Visibility ---------------- */

export interface GraphFilters {
  showPending: boolean
  showOrphans: boolean
  edgeGroups: EdgeGroup[]
}

export const ALL_EDGE_GROUPS: EdgeGroup[] = ['prerequisite', 'related', 'structure']

export const DEFAULT_FILTERS: GraphFilters = {
  showPending: true,
  showOrphans: true,
  edgeGroups: ALL_EDGE_GROUPS,
}

/**
 * Apply the view filters. Concepts in `keep` (the selection, the local-view
 * centre) stay visible whatever the filters say, so the panel never points
 * at something that isn't on the canvas.
 */
export function visibleGraph(
  nodes: GraphNode[],
  edges: GraphEdge[],
  filters: GraphFilters,
  keep: ReadonlySet<number> = new Set(),
  materialId: number | null = null,
): { nodes: GraphNode[]; edges: GraphEdge[] } {
  const groups = new Set(filters.edgeGroups)
  let shown = nodes.filter(
    n =>
      keep.has(n.id) ||
      ((filters.showPending || n.review_status !== 'pending') && (materialId === null || n.material_ids.includes(materialId))),
  )
  const ids = new Set(shown.map(n => n.id))
  const shownEdges = edges.filter(
    e =>
      ids.has(e.from) &&
      ids.has(e.to) &&
      groups.has(edgeMeta(e.type).group) &&
      (filters.showPending || e.review_status !== 'pending'),
  )
  if (!filters.showOrphans) {
    const connected = new Set(shownEdges.flatMap(e => [e.from, e.to]))
    shown = shown.filter(n => keep.has(n.id) || connected.has(n.id))
  }
  return { nodes: shown, edges: shownEdges }
}

export interface GraphSummary {
  concepts: number
  relations: number
  pendingConcepts: number
  pendingRelations: number
  orphans: number
}

export function graphSummary(nodes: GraphNode[], edges: GraphEdge[]): GraphSummary {
  const connected = new Set(edges.flatMap(e => [e.from, e.to]))
  return {
    concepts: nodes.length,
    relations: edges.length,
    pendingConcepts: nodes.filter(n => n.review_status === 'pending').length,
    pendingRelations: edges.filter(e => e.review_status === 'pending').length,
    orphans: nodes.filter(n => !connected.has(n.id)).length,
  }
}

/** Most concepts float alone: worth nudging the learner to connect them. */
export function isSparse(summary: GraphSummary): boolean {
  return summary.concepts >= 8 && summary.orphans / summary.concepts >= 0.6
}

/* ---------------- One concept's relations ---------------- */

export interface Relation {
  edge: GraphEdge
  other: GraphNode
  /** The other end's role from this concept's point of view, e.g. 先修 / 后续. */
  role: string
}

export interface RelationGroups {
  /** Needs to be understood first. */
  prerequisites: Relation[]
  /** Builds on this concept. */
  unlocks: Relation[]
  related: Relation[]
  structure: Relation[]
}

export function relationsOf(id: number, nodes: GraphNode[], edges: GraphEdge[]): RelationGroups {
  const byId = new Map(nodes.map(n => [n.id, n]))
  const out: RelationGroups = { prerequisites: [], unlocks: [], related: [], structure: [] }
  for (const edge of edges) {
    if (edge.from !== id && edge.to !== id) continue
    const outgoing = edge.from === id
    const other = byId.get(outgoing ? edge.to : edge.from)
    if (!other || other.id === id) continue
    const meta = edgeMeta(edge.type)
    const rel: Relation = { edge, other, role: meta.roles[outgoing ? 0 : 1] }
    if (edge.type === 'prerequisite_of') (outgoing ? out.unlocks : out.prerequisites).push(rel)
    else if (meta.group === 'related') out.related.push(rel)
    else out.structure.push(rel)
  }
  // What still needs a decision comes first.
  const order = (a: Relation, b: Relation) =>
    Number(b.edge.review_status === 'pending') - Number(a.edge.review_status === 'pending') ||
    a.other.name.localeCompare(b.other.name, 'zh-CN')
  for (const list of Object.values(out)) list.sort(order)
  return out
}

/** A relation can only be confirmed once both concepts are confirmed (the backend enforces this too). */
export function canConfirmEdge(edge: GraphEdge, byId: ReadonlyMap<number, GraphNode>): boolean {
  return [edge.from, edge.to].every(id => byId.get(id)?.review_status === 'confirmed')
}

export type RelationChoice = 'unlocks' | 'requires' | 'related'

export const RELATION_CHOICES: Array<{ value: RelationChoice; label: string }> = [
  { value: 'requires', label: '需要先会' },
  { value: 'unlocks', label: '学完能解锁' },
  { value: 'related', label: '相关' },
]

export function relationRequest(
  choice: RelationChoice,
  selfId: number,
  otherId: number,
): { from_concept_id: number; to_concept_id: number; edge_type: EdgeType } {
  if (choice === 'requires') return { from_concept_id: otherId, to_concept_id: selfId, edge_type: 'prerequisite_of' }
  if (choice === 'unlocks') return { from_concept_id: selfId, to_concept_id: otherId, edge_type: 'prerequisite_of' }
  return { from_concept_id: selfId, to_concept_id: otherId, edge_type: 'related_to' }
}

/* ---------------- Search ---------------- */

export function searchNodes(nodes: GraphNode[], query: string, limit = 8): GraphNode[] {
  const q = query.trim().toLowerCase()
  if (!q) return []
  return nodes
    .map(n => ({ n, name: n.name.toLowerCase() }))
    .filter(({ name }) => name.includes(q))
    .sort(
      (a, b) =>
        Number(b.name.startsWith(q)) - Number(a.name.startsWith(q)) ||
        nodeWeight(b.n) - nodeWeight(a.n) ||
        a.n.name.length - b.n.name.length,
    )
    .slice(0, limit)
    .map(({ n }) => n)
}

/* ---------------- Hand-offs ---------------- */

const LINK_LABEL: Array<[string, string]> = [
  ['note', '笔记'],
  ['wrong_question', '错题'],
  ['anki_card', '卡片'],
  ['question', '题目'],
  ['chapter', '章节'],
  ['material', '资料'],
]

export function linkSummary(node: GraphNode): Array<{ key: string; label: string; count: number }> {
  return LINK_LABEL.map(([key, label]) => ({ key, label, count: node.link_counts?.[key] ?? 0 })).filter(x => x.count > 0)
}

function nameList(relations: Relation[], max = 4): string {
  const names = relations.slice(0, max).map(r => `「${r.other.name}」`)
  return names.join('、') + (relations.length > max ? ` 等 ${relations.length} 个` : '')
}

/** What to ask the coach so it starts from the concept's place in the graph. */
export function coachAsk(node: GraphNode, relations: RelationGroups): string {
  const parts = [`帮我把「${node.name}」和相关的知识点串起来。`]
  if (relations.prerequisites.length) parts.push(`需要先会${nameList(relations.prerequisites)}。`)
  if (relations.unlocks.length) parts.push(`学完它可以继续学${nameList(relations.unlocks)}。`)
  if (relations.related.length) parts.push(`和它相关的有${nameList(relations.related)}。`)
  parts.push('先用两三个问题看看我是不是真的理解了它，再告诉我哪一环最薄弱。')
  return parts.join('')
}

export function coachRoute(node: GraphNode, relations: RelationGroups): string {
  return `/?${new URLSearchParams({ ask: coachAsk(node, relations), context: node.name })}`
}

export function evidenceRoute(id: number): string {
  return `/mastery?${new URLSearchParams({ view: 'concepts', concept: String(id) })}`
}

/* ---------------- Persisted view preferences ---------------- */

export interface GraphPrefs {
  colorMode: ColorMode
  filters: GraphFilters
}

export const DEFAULT_PREFS: GraphPrefs = { colorMode: 'mastery', filters: DEFAULT_FILTERS }

export function parsePrefs(raw: string | null): GraphPrefs {
  if (!raw) return DEFAULT_PREFS
  try {
    const v = JSON.parse(raw) as Partial<GraphPrefs>
    const f = (v.filters ?? {}) as Partial<GraphFilters>
    const groups = Array.isArray(f.edgeGroups) ? f.edgeGroups.filter(g => ALL_EDGE_GROUPS.includes(g)) : ALL_EDGE_GROUPS
    return {
      colorMode: v.colorMode === 'material' ? 'material' : 'mastery',
      filters: {
        showPending: typeof f.showPending === 'boolean' ? f.showPending : true,
        showOrphans: typeof f.showOrphans === 'boolean' ? f.showOrphans : true,
        edgeGroups: groups,
      },
    }
  } catch {
    return DEFAULT_PREFS
  }
}
