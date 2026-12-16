import {
  formatFocusMinutes,
  summarizeFocusEvidence,
  type FocusEvidenceReport,
  type FocusRange,
} from './focusStatsModel'

export const FOCUS_TASK_KEY = 'mnemox_pomodoro_focus_tasks'
export const FOCUS_SET_KEY = 'mnemox_pomodoro_task_sets'
export const DEFAULT_SET_ID = 'default'

export const FOCUS_SWATCHES = [
  'oklch(0.52 0.09 164)',
  'oklch(0.43 0.105 258)',
  'oklch(0.56 0.14 55)',
  'oklch(0.525 0.175 27)',
  'oklch(0.55 0.1 300)',
  'oklch(0.6 0.08 220)',
  'oklch(0.64 0.14 85)',
] as const

export interface FocusTaskSet {
  id: string
  name: string
  color: string
  createdAt: string
}

export interface FocusTaskItem {
  id: string
  title: string
  minutes: number
  setId: string
  color: string
  completed: boolean
  createdAt: string
  updatedAt: string
  completedAt?: string | null
  lastStartedAt?: string | null
}

export interface FocusPieSlice {
  id: string
  label: string
  minutes: number
  percent: number
  count: number
  color: string
}

export function normalizeFocusTitle(title: string | null | undefined): string {
  return (title ?? '').trim().toLowerCase()
}

export function focusTaskStorageKey(accountId: number | string | null | undefined): string {
  return `${FOCUS_TASK_KEY}:user:${accountId ?? 'guest'}`
}

export function focusSetStorageKey(accountId: number | string | null | undefined): string {
  return `${FOCUS_SET_KEY}:user:${accountId ?? 'guest'}`
}

function readJson<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key)
    return raw ? (JSON.parse(raw) as T) : fallback
  } catch {
    return fallback
  }
}

export function readFocusSets(accountId: number | string | null | undefined): FocusTaskSet[] {
  const list = readJson<FocusTaskSet[]>(focusSetStorageKey(accountId), [])
  const normalized = list
    .filter(item => item && typeof item.id === 'string' && typeof item.name === 'string')
    .map(item => (
      item.id === DEFAULT_SET_ID && (item.name === '待办' || !item.name.trim())
        ? { ...item, name: '独立待办' }
        : item
    ))
  if (normalized.some(item => item.id === DEFAULT_SET_ID)) {
    return normalized
  }
  return [
    { id: DEFAULT_SET_ID, name: '独立待办', color: FOCUS_SWATCHES[0], createdAt: new Date(0).toISOString() },
    ...normalized,
  ]
}

export function readFocusTasks(accountId: number | string | null | undefined): FocusTaskItem[] {
  const list = readJson<FocusTaskItem[]>(focusTaskStorageKey(accountId), [])
  return list.filter(item => item && typeof item.id === 'string' && typeof item.title === 'string')
}

export function writeFocusSets(accountId: number | string | null | undefined, sets: FocusTaskSet[]): void {
  try {
    localStorage.setItem(focusSetStorageKey(accountId), JSON.stringify(sets))
  } catch {
    /* localStorage may be unavailable in restricted contexts */
  }
}

export function writeFocusTasks(accountId: number | string | null | undefined, tasks: FocusTaskItem[]): void {
  try {
    localStorage.setItem(focusTaskStorageKey(accountId), JSON.stringify(tasks))
  } catch {
    /* localStorage may be unavailable in restricted contexts */
  }
}

/**
 * Attribute a Pomodoro session's task_name to its 2-level 待办集:
 * 1) Exact normalized match against user-created 待办 items.
 * 2) Optional prefix match (`集合名 · 任务名` or `集合名 / 任务名`).
 * 3) Fallback to `DEFAULT_SET_ID`.
 */
export function resolveRecordSetId(
  taskName: string | null | undefined,
  tasks: FocusTaskItem[],
  sets: FocusTaskSet[],
): string {
  const normName = normalizeFocusTitle(taskName)
  if (!normName) return DEFAULT_SET_ID

  const matchedTask = tasks.find(t => normalizeFocusTitle(t.title) === normName)
  if (matchedTask) {
    const validSet = sets.some(s => s.id === matchedTask.setId) ? matchedTask.setId : DEFAULT_SET_ID
    return validSet
  }

  for (const s of sets) {
    if (s.id === DEFAULT_SET_ID) continue
    const setNorm = normalizeFocusTitle(s.name)
    if (!setNorm) continue
    if (
      normName === setNorm ||
      normName.startsWith(`${setNorm} · `) ||
      normName.startsWith(`${setNorm}/`) ||
      normName.startsWith(`${setNorm} / `) ||
      normName.startsWith(`${setNorm} - `) ||
      normName.startsWith(`${setNorm}:`) ||
      normName.startsWith(`${setNorm}：`)
    ) {
      return s.id
    }
  }
  return DEFAULT_SET_ID
}

export function filterEvidenceBySet(
  report: FocusEvidenceReport,
  setId: string,
  tasks: FocusTaskItem[],
  sets: FocusTaskSet[],
): FocusEvidenceReport {
  if (!setId || setId === 'all') return report
  return {
    ...report,
    records: report.records.filter(r => resolveRecordSetId(r.task_name, tasks, sets) === setId),
  }
}

export function summarizeBySet(
  report: FocusEvidenceReport,
  range: FocusRange,
  currentDay: string,
  tasks: FocusTaskItem[],
  sets: FocusTaskSet[],
  en = false,
): { totalMinutes: number; items: FocusPieSlice[] } {
  const summary = summarizeFocusEvidence(report, range, currentDay)
  if (summary.tasks.length === 0) {
    return { totalMinutes: 0, items: [] }
  }
  const setById = new Map(sets.map(s => [s.id, s]))
  const buckets = new Map<string, { minutes: number; count: number; color: string; label: string }>()

  for (const task of summary.tasks) {
    const setId = resolveRecordSetId(task.title, tasks, sets)
    const setInfo = setById.get(setId)
    const defaultLabel = en ? 'Standalone' : '独立待办'
    const label = setId === DEFAULT_SET_ID
      ? (setInfo?.name === '独立待办' && en ? defaultLabel : (setInfo?.name || defaultLabel))
      : (setInfo?.name || defaultLabel)
    const color = setInfo?.color || FOCUS_SWATCHES[0]
    const cur = buckets.get(setId) ?? { minutes: 0, count: 0, color, label }
    cur.minutes += task.minutes
    cur.count += task.count
    buckets.set(setId, cur)
  }

  const totalMinutes = [...buckets.values()].reduce((sum, b) => sum + b.minutes, 0)
  const items: FocusPieSlice[] = [...buckets.entries()]
    .filter(([, b]) => b.minutes > 0)
    .sort((a, b) => b[1].minutes - a[1].minutes)
    .map(([id, b]) => ({
      id,
      label: b.label,
      minutes: b.minutes,
      percent: totalMinutes > 0 ? (b.minutes / totalMinutes) * 100 : 0,
      count: b.count,
      color: b.color,
    }))

  return { totalMinutes, items }
}

export { formatFocusMinutes }
