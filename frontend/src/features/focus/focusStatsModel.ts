
export interface FocusEvidenceRecord {
  included: boolean
  local_date: string | null
  local_hour?: number | null
  task_id: number | null
  task_name: string | null
  outcome: 'completed' | 'early_done' | 'interrupted' | 'in_progress'
  actual_minutes: number | null
  quality_flags: string[]
}

export interface FocusEvidenceReport {
  time_zone: string
  time_zone_source: string
  window: { first_local_date: string; last_local_date: string; days: number }
  coverage: { truncated: boolean; excluded_record_count: number }
  records: FocusEvidenceRecord[]
}

export type FocusRange = 'day' | 'week' | 'month' | 'all'
export interface FocusTaskSummary {
  title: string
  count: number
  minutes: number
  percent: number
  missingDurationCount: number
}
export interface FocusDailySummary {
  date: string
  count: number
  minutes: number
}
export interface FocusStudySummary {
  from: string
  to: string
  minutes: number
  count: number
  completedCount: number
  activeDays: number
  missingDurationCount: number
  hourCounts: number[]
  tasks: FocusTaskSummary[]
  daily: FocusDailySummary[]
}

function dateAtUTC(date: string): Date {
  return new Date(date + 'T00:00:00Z')
}

function shiftDay(date: string, amount: number): string {
  const d = dateAtUTC(date)
  d.setUTCDate(d.getUTCDate() + amount)
  return d.toISOString().slice(0, 10)
}

function rangeStart(date: string, range: FocusRange): string {
  if (range === 'all') return date
  if (range === 'month') return date.slice(0, 7) + '-01'
  if (range === 'week') {
    const weekday = dateAtUTC(date).getUTCDay()
    return shiftDay(date, -((weekday + 6) % 7))
  }
  return date
}

export function focusPeriodBounds(anchor: string, range: FocusRange): { first: string; last: string } {
  if (range === 'all') return { first: anchor, last: anchor }
  const first = rangeStart(anchor, range)
  if (range === 'day') return { first, last: first }
  if (range === 'week') return { first, last: shiftDay(first, 6) }
  const firstNextMonth = dateAtUTC(first)
  firstNextMonth.setUTCMonth(firstNextMonth.getUTCMonth() + 1)
  return { first, last: shiftDay(firstNextMonth.toISOString().slice(0, 10), -1) }
}

export function moveFocusPeriod(anchor: string, range: FocusRange, offset: number): string {
  const dt = dateAtUTC(anchor)
  if (range === 'week') dt.setUTCDate(dt.getUTCDate() + offset * 7)
  else if (range === 'month') {
    dt.setUTCDate(1)
    dt.setUTCMonth(dt.getUTCMonth() + offset)
  } else dt.setUTCDate(dt.getUTCDate() + offset)
  return dt.toISOString().slice(0, 10)
}

function actualMinutes(record: FocusEvidenceRecord): number | null {
  const n = record.actual_minutes
  if (n == null || !Number.isFinite(n) || n <= 0 || record.quality_flags.includes('duration_exceeds_elapsed')) {
    return null
  }
  return n
}

/** Match the backend behavior-evidence contract: only valid finished observations
 * with measured actual time count toward minutes. Never substitute planned time.
 * The server has already attributed each record to the learner's configured zone. */
export function summarizeFocusEvidence(
  report: FocusEvidenceReport,
  range: FocusRange,
  selectedDay?: string,
): FocusStudySummary {
  const to = range === 'day' && selectedDay ? selectedDay : report.window.last_local_date
  const from = range === 'all' ? report.window.first_local_date : rangeStart(to, range)
  const eligible = report.records.filter(r => r.included && r.local_date !== null && r.local_date >= from && r.local_date <= to)
  const daily = new Map<string, FocusDailySummary>()
  // For all-time, keep day-by-day chart bounded: count every eligible session
  // in totals but show only the most recent 31 days in the trend.
  const chartFrom = range === 'all' ? shiftDay(to, -30) : from
  for (let date = chartFrom; date <= to; date = shiftDay(date, 1)) {
    daily.set(date, { date, count: 0, minutes: 0 })
  }

  const tasks = new Map<string, { title: string; count: number; minutes: number; missingDurationCount: number }>()
  let totalMinutes = 0
  let missingDurationCount = 0
  let completedCount = 0
  const hourCounts = Array<number>(24).fill(0)
  for (const row of eligible) {
    const day = daily.get(row.local_date!)
    if (day) day.count += 1
    if (row.local_hour != null && row.local_hour >= 0 && row.local_hour < 24)
      hourCounts[row.local_hour] += 1
    if (row.outcome === 'completed' || row.outcome === 'early_done') completedCount += 1
    const name = row.task_name?.trim() || '未命名任务'
    const key = name.normalize('NFKC').toLocaleLowerCase()
    const task = tasks.get(key) ?? { title: name, count: 0, minutes: 0, missingDurationCount: 0 }
    task.count += 1
    const minutes = actualMinutes(row)
    if (minutes === null) {
      task.missingDurationCount += 1
      missingDurationCount += 1
    } else {
      task.minutes += minutes
      if (day) day.minutes += minutes
      totalMinutes += minutes
    }
    tasks.set(key, task)
  }
  const taskSummaries = Array.from(tasks.values()).map(value => ({
    title: value.title,
    count: value.count,
    minutes: Math.round(value.minutes * 100) / 100,
    percent: totalMinutes ? Math.round(value.minutes * 1000 / totalMinutes) / 10 : 0,
    missingDurationCount: value.missingDurationCount,
  })).sort((a, b) => b.minutes - a.minutes || a.title.localeCompare(b.title))

  return {
    from, to, minutes: Math.round(totalMinutes * 100) / 100, count: eligible.length,
    completedCount, activeDays: new Set(eligible.map(r => r.local_date)).size,
    missingDurationCount, hourCounts, tasks: taskSummaries,
    daily: [...daily.values()].map(d => ({ ...d, minutes: Math.round(d.minutes * 100) / 100 })),
  }
}

export function formatFocusMinutes(minutes: number): string {
  const value = Math.round(minutes)
  if (value < 60) return value + ' 分钟'
  const hours = Math.floor(value / 60)
  const left = value % 60
  return left ? hours + ' 小时 ' + left + ' 分钟' : hours + ' 小时'
}
