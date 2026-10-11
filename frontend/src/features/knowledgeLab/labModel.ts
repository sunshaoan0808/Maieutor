import type { Tone } from '../../ui'
import type { ExtractionRun, KnowledgeLabStatus } from '../../services/knowledgeLabApi'

/*
 * Pure helpers for Knowledge Lab: status labels, extraction-run lifecycle and
 * a readable summary of the graph runtime.
 */

export const TERMINAL_EXTRACTION = new Set(['succeeded', 'partial', 'failed', 'cancelled'])

export const isRunning = (run: ExtractionRun | null | undefined): boolean => run != null && !TERMINAL_EXTRACTION.has(run.status)

const STATUS: Record<string, { label: string; tone: Tone }> = {
  pending: { label: '待审核', tone: 'warning' },
  confirmed: { label: '已确认', tone: 'success' },
  rejected: { label: '已拒绝', tone: 'danger' },
  queued: { label: '排队中', tone: 'ink' },
  running: { label: '抽取中', tone: 'ink' },
  succeeded: { label: '完成', tone: 'success' },
  partial: { label: '部分完成', tone: 'warning' },
  failed: { label: '失败', tone: 'danger' },
  cancelled: { label: '已取消', tone: 'neutral' },
  not_registered: { label: '未登记', tone: 'neutral' },
  not_started: { label: '未开始', tone: 'neutral' },
  disabled: { label: '未启用', tone: 'neutral' },
}

export function statusMeta(status?: string | null): { label: string; tone: Tone } {
  const v = String(status || 'unknown')
  return STATUS[v] ?? { label: v, tone: 'neutral' }
}

export const LEARNING_STATUS: Record<string, { label: string; tone: Tone }> = {
  mastered: { label: '已掌握', tone: 'success' },
  weak: { label: '薄弱', tone: 'warning' },
}
export const learningStatus = (s: string) => LEARNING_STATUS[s] ?? { label: '未学习', tone: 'neutral' as Tone }

export const RELATION_LABEL: Record<string, string> = {
  about: '主题',
  uses: '使用',
  applies_to: '适用于',
  exemplifies: '例证',
}

export type ClaimFilter = 'all' | 'pending' | 'confirmed' | 'rejected'

export interface Readiness {
  enabled: boolean
  backend: string
  primaryReady: boolean
  servingReady: boolean
  caughtUp: boolean
}

export function readinessOf(status: KnowledgeLabStatus | null | undefined): Readiness {
  const g = status?.graph_runtime ?? null
  return {
    enabled: Boolean(status?.enabled),
    backend: String(g?.effective_backend ?? g?.selected_backend ?? g?.configured_backend ?? 'sql'),
    primaryReady: Boolean(g?.primary_ready),
    servingReady: Boolean(g?.serving_ready),
    caughtUp: Boolean(g?.projection?.caught_up),
  }
}

export const score = (v: number | null | undefined) => (Number.isFinite(v) ? Number(v).toFixed(2) : '—')

/** Case-insensitive name filter that keeps the original order. */
export function filterByName<T extends { name: string }>(items: T[], query: string, max = 60): T[] {
  const q = query.trim().toLowerCase()
  const hits = q ? items.filter(i => i.name.toLowerCase().includes(q)) : items
  return hits.slice(0, max)
}
