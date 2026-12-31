
import { describe, expect, it } from 'vitest'
import { focusPeriodBounds, formatFocusMinutes, moveFocusPeriod, summarizeFocusEvidence, type FocusEvidenceRecord, type FocusEvidenceReport } from './focusStatsModel'
import {
  DEFAULT_SET_ID,
  filterEvidenceBySet,
  summarizeBySet,
  type FocusTaskItem,
  type FocusTaskSet,
} from './focusTodoSets'

const evidence = (date: string, task: string, minutes: number | null, options?: Partial<FocusEvidenceRecord>): FocusEvidenceRecord => ({
  included: true,
  local_date: date,
  task_id: null,
  task_name: task,
  outcome: 'completed',
  actual_minutes: minutes,
  quality_flags: [],
  ...options,
})

const report: FocusEvidenceReport = {
  time_zone: 'Asia/Shanghai',
  time_zone_source: 'coach_preference',
  window: { first_local_date: '2026-10-16', last_local_date: '2026-11-15', days: 31 },
  coverage: { truncated: false, excluded_record_count: 1 },
  records: [
    evidence('2026-11-15', 'Agent 学习', 25),
    evidence('2026-11-15', 'RAG 实践', 15),
    evidence('2026-11-15', 'Agent 学习', 20),
    evidence('2026-11-15', '工具调研', null, { outcome: 'interrupted' }),
    evidence('2026-11-15', '演示案例', 100, { included: false }),
    evidence('2026-11-13', 'RAG 实践', 30),
    evidence('2026-11-02', 'Agent 学习', 50),
    evidence('2026-10-31', '不在本月', 90),
  ],
}

describe('study time summary', () => {
  it('totals actual minutes per day and groups all tasks with percentages', () => {
    const day = summarizeFocusEvidence(report, 'day')
    expect(day.from).toBe('2026-11-15')
    expect(day.minutes).toBe(60)
    expect(day.count).toBe(4)
    expect(day.completedCount).toBe(3)
    expect(day.missingDurationCount).toBe(1)
    expect(day.tasks).toEqual([
      { title: 'Agent 学习', count: 2, minutes: 45, percent: 75, missingDurationCount: 0 },
      { title: 'RAG 实践', count: 1, minutes: 15, percent: 25, missingDurationCount: 0 },
      { title: '工具调研', count: 1, minutes: 0, percent: 0, missingDurationCount: 1 },
    ])
  })

  it('uses Monday-to-today for this week and calendar month for this month', () => {
    const week = summarizeFocusEvidence(report, 'week')
    expect(week.from).toBe('2026-11-09')
    expect(week.to).toBe('2026-11-15')
    expect(week.minutes).toBe(90)
    expect(week.activeDays).toBe(2)
    expect(week.daily).toHaveLength(7)
    const month = summarizeFocusEvidence(report, 'month')
    expect(month.from).toBe('2026-11-01')
    expect(month.minutes).toBe(140)
    expect(month.daily).toHaveLength(15)
    expect(month.tasks.map(t => t.title)).not.toContain('不在本月')
  })

  it('supports a selected historical day and does not substitute unreliable duration', () => {
    const date = summarizeFocusEvidence(report, 'day', '2026-11-13')
    expect(date.minutes).toBe(30)
    expect(date.tasks).toHaveLength(1)
    const withBadDuration = {
      ...report,
      records: [...report.records, evidence('2026-11-15', '不可信实际时长', 999, { quality_flags: ['duration_exceeds_elapsed'] })],
    }
    const result = summarizeFocusEvidence(withBadDuration, 'day')
    expect(result.minutes).toBe(60)
    expect(result.missingDurationCount).toBe(2)
  })

  it('shows all-time task shares and heatmap hours without losing older active days', () => {
    const history = { ...report, window: { ...report.window, first_local_date: '2025-07-01', days: 503 }, records: [
      ...report.records,
      evidence('2025-07-01', '老项目', 60, { local_hour: 21 }),
      evidence('2026-11-15', 'Agent 学习', 20, { local_hour: 21 }),
    ] }
    const all = summarizeFocusEvidence(history, 'all')
    expect(all.minutes).toBe(310)
    expect(all.activeDays).toBe(5)
    expect(all.daily).toHaveLength(31)
    expect(all.tasks.some(t => t.title === '老项目' && t.minutes === 60)).toBe(true)
    expect(all.hourCounts[21]).toBe(2)
  })

  it('bounds calendar months and week navigation correctly', () => {
    expect(focusPeriodBounds('2026-11-15', 'week')).toEqual({ first: '2026-11-09', last: '2026-11-15' })
    expect(focusPeriodBounds('2024-02-12', 'month')).toEqual({ first: '2024-02-01', last: '2024-02-29' })
    expect(moveFocusPeriod('2026-11-15', 'month', -1)).toBe('2026-10-01')
    expect(moveFocusPeriod('2026-11-15', 'week', -1)).toBe('2026-11-08')
  })

  it('formats hour totals in a human readable way', () => {
    expect(formatFocusMinutes(25)).toBe('25 分钟')
    expect(formatFocusMinutes(60)).toBe('1 小时')
    expect(formatFocusMinutes(140)).toBe('2 小时 20 分钟')
  })

  it('filters and summarizes study evidence by 2-level todo collection', () => {
    const sets: FocusTaskSet[] = [
      { id: DEFAULT_SET_ID, name: '独立待办', color: '#448', createdAt: '' },
      { id: 'set-agent', name: '学习 Agent', color: '#386', createdAt: '' },
    ]
    const tasks: FocusTaskItem[] = [
      { id: 't1', title: 'Agent 学习', minutes: 25, setId: 'set-agent', color: '#386', completed: false, createdAt: '', updatedAt: '' },
    ]
    const weekReport: FocusEvidenceReport = {
      ...report,
      records: [
        ...report.records,
        evidence('2026-11-15', '学习 Agent · 第二章', 10),
      ],
    }

    const filtered = filterEvidenceBySet(weekReport, 'set-agent', tasks, sets)
    expect(filtered.records.every(r => r.task_name === 'Agent 学习' || r.task_name === '学习 Agent · 第二章')).toBe(true)
    expect(summarizeFocusEvidence(filtered, 'week').minutes).toBe(55)
    expect(filterEvidenceBySet(weekReport, 'all', tasks, sets).records).toHaveLength(weekReport.records.length)

    const grouped = summarizeBySet(weekReport, 'week', '2026-11-15', tasks, sets, false)
    expect(grouped.totalMinutes).toBe(100)
    expect(grouped.items).toHaveLength(2)
    expect(grouped.items[0]).toMatchObject({ id: 'set-agent', label: '学习 Agent', minutes: 55 })
    expect(grouped.items[1]).toMatchObject({ id: DEFAULT_SET_ID, label: '独立待办', minutes: 45 })
  })
})
