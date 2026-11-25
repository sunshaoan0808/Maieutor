import type { EDAReport } from '../../services/analyticsApi'
import { addDays, formatWeekday } from '../../lib/dates'
import { getLocale } from '../../i18n'

/*
 * View model for 学习报告. Everything the charts need is derived here so the
 * components only draw. Units: minutes for time, 0–100 for rates.
 */

export type Period = 7 | 30 | 90

/** "25 分钟" below an hour, "1.6 小时" from an hour up. */
export function formatMinutes(min: number | null | undefined): string {
  if (min == null || !Number.isFinite(min)) return getLocale() === 'en-US' ? 'Unknown' : '未知'
  const m = Math.max(0, min)
  if (m < 60) return getLocale() === 'en-US' ? `${Math.round(m)} min` : `${Math.round(m)} 分钟`
  const h = m / 60
  const value = h >= 10 ? Math.round(h) : Number(h.toFixed(1))
  return getLocale() === 'en-US' ? `${value} hr` : `${value} 小时`
}

/** Clean axis ticks from 0 to at least `max` (0 / 10 / 20 / 30 …). */
export function niceTicks(max: number, count = 4): number[] {
  const top = Math.max(1, max)
  const raw = top / count
  const mag = 10 ** Math.floor(Math.log10(raw))
  const step = [1, 2, 2.5, 5, 10].map(f => f * mag).find(s => s >= raw) ?? 10 * mag
  const ticks: number[] = []
  for (let v = 0; v < top + step * 0.999; v += step) ticks.push(Number(v.toFixed(6)))
  return ticks
}

/** Which day indexes get an x-axis label: sparse, always including the last. */
export function labelledDays(n: number): Set<number> {
  const every = n <= 10 ? 1 : n <= 35 ? 7 : 14
  const out = new Set<number>()
  for (let i = n - 1; i >= 0; i -= every) out.add(i)
  return out
}

/** "2026-09-25" → "9/25" */
export function shortMD(iso: string): string {
  const [, m, d] = iso.split('-').map(Number)
  return `${m}/${d}`
}

/* ---------------- Session outcomes ---------------- */

export type OutcomeKey = 'completed' | 'early_done' | 'interrupted' | 'distracted' | 'other'

export interface Outcome {
  key: OutcomeKey
  label: string
  count: number
}

/**
 * Split all focus sessions into outcomes. The backend reports completion as a
 * rate and stop reasons as counts (its "early_done" means finished early, not
 * completed), so full completions are derived from the rate.
 */
export function outcomesOf(summary: Pick<EDAReport['summary'], 'pomodoro_count' | 'completion_rate' | 'stop_reason_counts'>): Outcome[] {
  const total = Math.max(0, Math.round(summary.pomodoro_count ?? 0))
  const reasons = summary.stop_reason_counts ?? {}
  const completed = Math.min(total, Math.max(0, Math.round(reasons.completed ?? (total * (summary.completion_rate ?? 0)) / 100)))
  const early = Math.max(0, Math.round(reasons.early_done ?? 0))
  const interrupted = Math.max(0, Math.round(reasons.interrupted ?? 0))
  const distracted = Math.max(0, Math.round(reasons.distracted ?? 0))
  const other = Math.max(0, total - completed - early - interrupted - distracted)
  return [
    { key: 'completed' as const, label: '完整完成', count: completed },
    { key: 'early_done' as const, label: '提前完成', count: early },
    { key: 'interrupted' as const, label: '临时中断', count: interrupted },
    { key: 'distracted' as const, label: '走神停下', count: distracted },
    { key: 'other' as const, label: '未记录原因', count: other },
  ].filter(o => o.count > 0)
}

/* ---------------- Time of day ---------------- */

/** Hours covered by a window like "20:00-21:00" or "23:00-01:00" (end exclusive). */
export function windowHours(window: string | null | undefined): Set<number> {
  const m = /^(\d{1,2}):\d{2}\s*[-–~]\s*(\d{1,2}):\d{2}$/.exec((window ?? '').trim())
  const out = new Set<number>()
  if (!m) return out
  const start = Number(m[1]) % 24
  const end = Number(m[2]) % 24
  let h = start
  for (let guard = 0; guard < 24; guard++) {
    out.add(h)
    h = (h + 1) % 24
    if (h === end) break
  }
  return out
}

/** Five sequential steps (1–5) by share of the maximum; 0 means none. */
export function heatLevel(value: number | null, max: number): 0 | 1 | 2 | 3 | 4 | 5 {
  if (value == null || !(value > 0) || !(max > 0)) return 0
  const r = value / max
  if (r > 0.8) return 5
  if (r > 0.6) return 4
  if (r > 0.4) return 3
  if (r > 0.2) return 2
  return 1
}

export interface HeatGrid {
  weekdays: string[]
  /** [weekday][hour] minutes */
  cells: Array<Array<number | null>>
  hourTotals: number[]
  dayTotals: number[]
  max: number
}

export function heatGrid(report: Pick<EDAReport, 'charts'>): HeatGrid {
  const hm = report.charts?.hour_week_heatmap
  // The API weekdays are Chinese display labels; the indexed weekday is stable.
  const weekdays = Array.from({ length: 7 }, (_, i) => formatWeekday(addDays('2026-10-12', i)))
  const cells = Array.from({ length: 7 }, () => Array.from({ length: 24 }, (): number | null => null))
  for (const [hour, day, minutes] of hm?.points ?? []) {
    if (day >= 0 && day < 7 && hour >= 0 && hour < 24 && minutes != null) cells[day][hour] = (cells[day][hour] ?? 0) + minutes
  }
  const hourTotals = Array.from({ length: 24 }, (_, h) => cells.reduce((s, row) => s + (row[h] ?? 0), 0))
  const dayTotals = cells.map(row => row.reduce<number>((s, v) => s + (v ?? 0), 0))
  const max = Math.max(0, ...cells.flat().map(v => v ?? 0))
  return { weekdays, cells, hourTotals, dayTotals, max }
}

/* ---------------- Captions (computed, not canned) ---------------- */

export function trendCaption(report: Pick<EDAReport, 'daily_points' | 'summary' | 'period_days'>): string {
  const pts = report.daily_points ?? []
  const total = report.summary?.total_minutes
  const active = pts.filter(p => (p.study_minutes ?? 0) > 0).length
  if (active === 0) return `近 ${report.period_days} 天还没有可用的实际时长记录。`
  const best = pts.reduce((a, b) => ((b.study_minutes ?? 0) > (a.study_minutes ?? 0) ? b : a))
  return `近 ${report.period_days} 天已记录 ${formatMinutes(total)}，其中 ${active} 天有实际时长；记录时长最多的一天是 ${shortMD(best.date)}，${formatMinutes(best.study_minutes)}。`
}

export function timeCaption(grid: HeatGrid): string {
  const total = grid.hourTotals.reduce((a, b) => a + b, 0)
  if (total === 0) return '还没有可用的实际时长记录。没有记录不代表没有学习。'
  const peakDay = grid.dayTotals.indexOf(Math.max(...grid.dayTotals))
  const parts = []
  parts.push(`${grid.weekdays[peakDay]}的已记录实际时长最多`)
  return `${parts.join('，')}。时段按结束时间归集，不代表学习效率。`
}

/* ---------------- Risk (daily intervention) ---------------- */

export const RISK_META: Record<string, { label: string; tone: 'success' | 'warning' | 'danger' }> = {
  low: { label: '节奏正常', tone: 'success' },
  medium: { label: '需要留意', tone: 'warning' },
  high: { label: '今天有点危险', tone: 'danger' },
}

/* ---------------- Learner profile (merged from 学习画像) ---------------- */

const EVIDENCE_LIMITATION_LABELS: Record<string, string> = {
  descriptive_observations_not_traits: '这里只描述已记录的学习行为，不把这些观察当作固定特质或能力判断。',
  unrecorded_activity_unknown: '未记录的学习活动无法判断，因此统计只代表已经记录下来的部分。',
  task_context_is_current_not_historical: '任务上下文使用当前信息，可能不能完整还原记录发生时的历史状态。',
  group_counts_do_not_prove_independence: '不同记录分组的数量不能证明这些记录彼此独立，统计结果只作描述。',
  limited_task_context_coverage: '当前任务情境覆盖较少，暂不适合比较不同任务类型之间的表现。',
  time_zone_not_confirmed: '统计时区尚未由你确认，跨时区记录的日期归属可能存在偏差。',
  record_limit_reached: '记录数量较多，本次统计只覆盖部分历史数据。',
}

/** Convert stable backend limitation codes into user-facing Chinese copy. */
export function evidenceLimitationLabel(raw: string): string {
  const value = String(raw ?? '').trim()
  if (!value) return ''
  if (EVIDENCE_LIMITATION_LABELS[value]) return EVIDENCE_LIMITATION_LABELS[value]
  // Already-written prose (for compatibility / tests) should pass through.
  if (!/^[a-z0-9_:-]+$/i.test(value)) return value
  // Never leak a new internal machine code into the learner-facing report.
  return '这项统计还有额外限制，当前界面暂未提供更详细的说明。'
}

/** Weak knowledge points in the backend's order, trimmed, unique, capped. */
export function weakPointsOf(raw: unknown, max = 10): string[] {
  if (!Array.isArray(raw)) return []
  const out: string[] = []
  for (const item of raw) {
    let name: unknown = item
    if (item && typeof item === 'object') {
      const rec = item as Record<string, unknown>
      name = rec.knowledge_point ?? rec.name
    }
    if (typeof name !== 'string') continue
    const v = name.trim()
    if (v && !out.includes(v)) out.push(v)
    if (out.length >= max) break
  }
  return out
}

/* ---------------- Deep links into the report ---------------- */

const HASH_TARGETS: Record<string, string> = {
  today: 'report-today',
  intervention: 'report-today',
  profile: 'report-profile',
  understanding: 'report-understanding',
}

/**
 * Section to scroll to for a URL. Keeps old links working: the daily
 * intervention (`?tab=intervention`) and the former profile page (`#profile`).
 */
export function reportTarget(search: string, hash: string): string | null {
  if (new URLSearchParams(search).get('tab') === 'intervention') return 'report-today'
  return HASH_TARGETS[hash.replace(/^#/, '')] ?? null
}
