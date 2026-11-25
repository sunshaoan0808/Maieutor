import type { ChapterProgressSnapshot, ConceptFact, PracticeWay } from '../services/learningApi'

/*
 * Pure diff between two chapter snapshots. A dot's shade is a fact (how many
 * practice ways touched the concept), never an estimate, so this stays honest
 * while chapter mastery is uncalibrated (D5).
 */

export const PRACTICE_WAYS: PracticeWay[] = ['explanation', 'quiz', 'review', 'application']
export type DotLevel = 0 | 1 | 2 | 3
export type DotChange = 'none' | 'lit' | 'deepened' | 'dimmed' | 'unlit'

export interface DotModel {
  id: number
  name: string
  level: DotLevel
  prevLevel: DotLevel
  change: DotChange
  ways: PracticeWay[]
  attention: ConceptFact['attention']
  /** The amber ring appeared with this change (draw it, rather than show it). */
  attentionNew: boolean
  lastEvidenceAt: string | null
}

export interface ProgressDiff {
  dots: DotModel[]
  total: number
  observedBefore: number
  observedAfter: number
  waysBefore: Set<PracticeWay>
  waysAfter: Set<PracticeWay>
  litNames: string[]
  againCount: number
  attentionNames: string[]
  /** Something visible moved; when false the panel renders statically. */
  changed: boolean
  /** True when the chapter has no extracted concepts at all. */
  noConcepts: boolean
}

export const levelOf = (ways: readonly PracticeWay[] | undefined): DotLevel =>
  Math.min(3, ways?.length ?? 0) as DotLevel

function waysOf(snapshot: ChapterProgressSnapshot | null | undefined): Set<PracticeWay> {
  const out = new Set<PracticeWay>()
  if (!snapshot) return out
  for (const way of PRACTICE_WAYS) if ((snapshot.source_counts?.[way] ?? 0) > 0) out.add(way)
  for (const concept of snapshot.concepts ?? []) for (const way of concept.ways) out.add(way)
  return out
}

export function diffProgress(
  before: ChapterProgressSnapshot | null | undefined,
  after: ChapterProgressSnapshot | null | undefined,
): ProgressDiff {
  const prior = new Map((before?.concepts ?? []).map(concept => [concept.id, concept]))
  const current = after?.concepts ?? before?.concepts ?? []
  const dots: DotModel[] = current.map(concept => {
    const previous = before ? prior.get(concept.id) : concept
    const level = levelOf(concept.ways)
    const prevLevel = levelOf(previous?.ways)
    const change: DotChange = level === prevLevel ? 'none'
      : prevLevel === 0 ? 'lit'
        : level === 0 ? 'unlit'
          : level > prevLevel ? 'deepened' : 'dimmed'
    return {
      id: concept.id, name: concept.name, level, prevLevel, change, ways: concept.ways,
      attention: concept.attention,
      attentionNew: !!concept.attention && !!before && !previous?.attention,
      lastEvidenceAt: concept.last_evidence_at,
    }
  })
  const observed = (snapshot: ChapterProgressSnapshot | null | undefined, fallback: number) =>
    snapshot?.concepts ? snapshot.concepts.filter(c => c.ways.length > 0).length : (snapshot?.observed_concepts ?? fallback)
  const observedAfter = observed(after, 0)
  const observedBefore = before ? observed(before, observedAfter) : observedAfter
  const waysAfter = waysOf(after ?? before)
  const waysBefore = before ? waysOf(before) : waysAfter
  const lit = dots.filter(dot => dot.change === 'lit')
  const again = dots.filter(dot => dot.change === 'none' && dot.level > 0 && before
    && dot.lastEvidenceAt !== (prior.get(dot.id)?.last_evidence_at ?? null))
  const changed = dots.some(dot => dot.change !== 'none' || dot.attentionNew)
    || observedBefore !== observedAfter || [...waysAfter].some(way => !waysBefore.has(way))
    || [...waysBefore].some(way => !waysAfter.has(way))
  return {
    dots, total: after?.total_concepts ?? current.length, observedBefore, observedAfter,
    waysBefore, waysAfter,
    litNames: lit.map(dot => dot.name),
    againCount: again.length + dots.filter(dot => dot.change === 'deepened').length,
    attentionNames: dots.filter(dot => dot.attention).map(dot => dot.name),
    changed,
    noConcepts: (after ?? before)?.reason === 'no_concepts' || ((after ?? before)?.total_concepts === 0),
  }
}

/** Stagger that keeps a whole wave under ~900ms regardless of dot count. */
export function staggerFor(changedCount: number): number {
  if (changedCount <= 1) return 0
  return Math.min(70, Math.floor(640 / (changedCount - 1)))
}

/** Names list "A、B、C 等 5 个" — capped so the summary stays one line. */
export function joinNames(names: string[], max = 3, separator = '、'): { shown: string; rest: number } {
  return { shown: names.slice(0, max).join(separator), rest: Math.max(0, names.length - max) }
}

/*
 * "Since last visit": compare each chapter's dot levels with the snapshot the
 * learner last saw on this device. First sight of a chapter never glows.
 */
const SEEN_PREFIX = 'mx-concepts-seen:'

export function readSeen(scope: string): Record<string, Record<string, number>> {
  try { return JSON.parse(localStorage.getItem(SEEN_PREFIX + scope) || '{}') } catch { return {} }
}

export function glowSinceLastVisit(
  seen: Record<string, Record<string, number>>,
  snapshots: Array<Pick<ChapterProgressSnapshot, 'chapter_id' | 'concepts'>>,
): Map<number, Set<number>> {
  const out = new Map<number, Set<number>>()
  for (const snapshot of snapshots) {
    const before = seen[String(snapshot.chapter_id)]
    if (!before) continue
    const ids = new Set((snapshot.concepts ?? [])
      .filter(concept => levelOf(concept.ways) > (before[String(concept.id)] ?? 0))
      .map(concept => concept.id))
    if (ids.size) out.set(snapshot.chapter_id, ids)
  }
  return out
}

export function writeSeen(scope: string, snapshots: Array<Pick<ChapterProgressSnapshot, 'chapter_id' | 'concepts'>>) {
  const seen = readSeen(scope)
  for (const snapshot of snapshots) {
    if (!snapshot.concepts) continue
    seen[String(snapshot.chapter_id)] = Object.fromEntries(snapshot.concepts.map(c => [String(c.id), levelOf(c.ways)]))
  }
  try { localStorage.setItem(SEEN_PREFIX + scope, JSON.stringify(seen)) } catch { /* private mode */ }
}
