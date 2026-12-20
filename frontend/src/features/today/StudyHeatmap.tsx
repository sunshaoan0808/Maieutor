import { useMemo, useState, type KeyboardEvent } from 'react'
import { useNavigate } from 'react-router-dom'
import { Tooltip } from '../../ui'
import { getLocale, tr, trf } from '../../i18n'
import { addDays as addPlainDays, formatMonthDay, localDay } from '../../lib/dates'
import type { DailyStatsResponse } from '../../services/pomodoroApi'
import s from './today.module.css'

// Monday 2026-11-30 .. Sunday 2026-12-06 gives locale-aware narrow weekday headers.
const MONDAY_ANCHOR = '2026-11-30'

function parseLocalDay(day: string): Date {
  const [y, m, d] = day.split('-').map(Number)
  return new Date(y, m - 1, d)
}

function heatLevel(minutes: number): 0 | 1 | 2 | 3 | 4 {
  if (minutes <= 0) return 0
  if (minutes < 20) return 1
  if (minutes < 45) return 2
  if (minutes < 90) return 3
  return 4
}

export function StudyHeatmap({
  days,
  today = localDay(),
  loading = false,
}: {
  days: DailyStatsResponse[]
  today?: string
  loading?: boolean
}) {
  const navigate = useNavigate()
  const [focusedDay, setFocusedDay] = useState(today)
  const { cells, activeDays, totalMinutes } = useMemo(() => {
    const minutesByDay = new Map<string, number>()
    for (const row of days) {
      if (!row?.date) continue
      minutesByDay.set(row.date, Math.round(row.total_minutes ?? 0))
    }

    const todayDate = parseLocalDay(today)
    // Align a 5-week (35-day) Monday-first grid so the final row contains today.
    const weekdayIdx = (todayDate.getDay() + 6) % 7 // Mon=0 .. Sun=6
    const gridEndOffset = 6 - weekdayIdx
    const gridStartOffset = gridEndOffset - 34

    const list: Array<{
      day: string
      minutes: number
      level: 0 | 1 | 2 | 3 | 4
      isToday: boolean
      isFuture: boolean
      label: string
    }> = []

    let active = 0
    let total = 0
    for (let offset = gridStartOffset; offset <= gridEndOffset; offset++) {
      const day = addPlainDays(today, offset)
      const isFuture = day > today
      const minutes = isFuture ? 0 : (minutesByDay.get(day) ?? 0)
      if (!isFuture && minutes > 0) {
        active += 1
        total += minutes
      }
      const dateText = formatMonthDay(day)
      const label = isFuture
        ? dateText
        : minutes > 0
          ? trf('{0} · 学习 {1} 分钟', [dateText, minutes])
          : trf('{0} · 未记录学习', [dateText])
      list.push({
        day,
        minutes,
        level: heatLevel(minutes),
        isToday: day === today,
        isFuture,
        label,
      })
    }

    return { cells: list, activeDays: active, totalMinutes: total }
  }, [days, today])

  const weekdayLabels = useMemo(() => {
    const fmt = new Intl.DateTimeFormat(getLocale(), { weekday: 'narrow', timeZone: 'UTC' })
    return Array.from({ length: 7 }, (_, i) => {
      const [y, m, d] = addPlainDays(MONDAY_ANCHOR, i).split('-').map(Number)
      return fmt.format(new Date(Date.UTC(y, m - 1, d)))
    })
  }, [])

  const tabDay = cells.some(cell => cell.day === focusedDay && !cell.isFuture) ? focusedDay : today
  const moveFocus = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.altKey || event.metaKey || event.shiftKey || event.defaultPrevented) return
    const buttons = event.currentTarget.querySelectorAll<HTMLButtonElement>('button:not(:disabled)')
    const index = Array.from(buttons).findIndex(button => button === event.target)
    if (index < 0) return
    const weekStart = index - index % 7
    let next: number
    switch (event.key) {
      case 'ArrowLeft': next = index - 1; break
      case 'ArrowRight': next = index + 1; break
      case 'ArrowUp': next = index - 7; break
      case 'ArrowDown': next = index + 7; break
      case 'Home': next = event.ctrlKey ? 0 : weekStart; break
      case 'End': next = event.ctrlKey ? buttons.length - 1 : Math.min(weekStart + 6, buttons.length - 1); break
      default: return
    }
    event.preventDefault()
    buttons[next]?.focus()
  }

  return (
    <section className={s.bentoCard} aria-label={tr('近一月学习热力图')}>
      <div className={s.cardHead}>
        <div className={s.cardTitleWrap}>
          <h2 className={s.cardTitle}>{tr('近一月学习')}</h2>
          {!loading && (
            <span className={s.cardMeta}>
              {activeDays > 0
                ? trf('活跃 {0} 天 · 共 {1} 分钟', [activeDays, totalMinutes])
                : tr('本月暂无专注记录')}
            </span>
          )}
        </div>
      </div>

      <div className={s.heatmapBody}>
        <div className={s.heatmapWeekdays} aria-hidden="true">
          {weekdayLabels.map((w, idx) => (
            <span key={idx}>{w}</span>
          ))}
        </div>

        <div className={s.heatmapGrid} role="grid" aria-label={tr('近 35 天每日学习强度')} onKeyDown={moveFocus}>
          {Array.from({ length: 5 }, (_, week) => (
            <div role="row" key={week} className={s.heatmapWeek}>
              {cells.slice(week * 7, week * 7 + 7).map(cell => (
                <Tooltip key={cell.day} label={cell.label} disabled={cell.isFuture}>
                  <button
                    type="button"
                    role="gridcell"
                    className={s.heatmapCell}
                    data-day={cell.day}
                    data-level={cell.level}
                    data-today={cell.isToday || undefined}
                    data-future={cell.isFuture || undefined}
                    disabled={cell.isFuture}
                    aria-current={cell.isToday ? 'date' : undefined}
                    aria-label={cell.label}
                    tabIndex={cell.day === tabDay ? 0 : -1}
                    onFocus={() => setFocusedDay(cell.day)}
                    onClick={() => navigate(`/plans?date=${cell.day}`)}
                  />
                </Tooltip>
              ))}
            </div>
          ))}
        </div>

        <div className={s.heatmapLegend} aria-hidden="true">
          <span>{tr('少')}</span>
          {([0, 1, 2, 3, 4] as const).map(lvl => (
            <i key={lvl} className={s.heatmapLegendBox} data-level={lvl} />
          ))}
          <span>{tr('多')}</span>
        </div>
      </div>
    </section>
  )
}
