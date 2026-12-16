import { useEffect, useState } from 'react'
import { fetchReadingStats, type ReadingStats } from '../../services/readingStatsApi'
import { tr, trf } from '../../i18n'
import s from './ReadingStatsCard.module.css'

type StatsState =
  | { status: 'loading' }
  | { status: 'ready'; data: ReadingStats | null }
  | { status: 'error' }

function safeSeconds(value: unknown): number {
  return typeof value === 'number' && Number.isFinite(value) ? Math.max(0, Math.round(value)) : 0
}

function formatToday(seconds: unknown): string {
  const safe = safeSeconds(seconds)
  if (safe < 60) return trf('{0} 秒', [safe])
  return trf('{0} 分钟', [Math.floor(safe / 60)])
}

function formatDuration(seconds: unknown): string {
  const safe = safeSeconds(seconds)
  if (safe < 60) return trf('{0} 秒', [safe])
  const minutes = Math.floor(safe / 60)
  if (minutes < 60) return trf('{0} 分钟', [minutes])
  const hours = Math.floor(minutes / 60)
  const rest = minutes % 60
  return rest > 0
    ? trf('{0} 小时 {1} 分钟', [hours, rest])
    : trf('{0} 小时', [hours])
}

function formatPeakHour(value: unknown): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—'
  const hour = Math.min(23, Math.max(0, Math.floor(value)))
  return `${String(hour).padStart(2, '0')}:00`
}

function normalizeHourly(value: unknown): number[] {
  const source = Array.isArray(value) ? value : []
  return Array.from({ length: 24 }, (_, hour) => safeSeconds(source[hour]))
}

export function ReadingStatsCard() {
  const [state, setState] = useState<StatsState>({ status: 'loading' })

  useEffect(() => {
    let alive = true
    fetchReadingStats(30)
      .then(data => {
        if (alive) setState({ status: 'ready', data })
      })
      .catch(() => {
        if (alive) setState({ status: 'error' })
      })
    return () => {
      alive = false
    }
  }, [])

  if (state.status === 'error') return null

  if (state.status === 'loading') {
    return (
      <section className={s.card} aria-label={tr('阅读统计')} data-testid="reading-stats-loading">
        <div className={s.loadingLine} />
        <div className={s.loadingMetrics}>
          {[0, 1, 2, 3].map(index => <div key={index} className={s.loadingBlock} />)}
        </div>
        <div className={s.loadingChart} />
      </section>
    )
  }

  const stats = state.data
  const days = typeof stats?.days === 'number' && Number.isFinite(stats.days) ? stats.days : 30
  const hourly = normalizeHourly(stats?.hourly)
  const peakValue = Math.max(1, ...hourly)

  return (
    <section className={s.card} aria-labelledby="reading-stats-title" data-testid="reading-stats-card">
      <header className={s.head}>
        <h2 id="reading-stats-title" className={s.title}>
          {tr('阅读统计')}
        </h2>
        <span className={s.window}>{trf('近 {0} 天', [days])}</span>
      </header>

      <dl className={s.metrics}>
        <div className={s.metric}>
          <dt>{tr('今日阅读')}</dt>
          <dd>{formatToday(stats?.today_seconds)}</dd>
        </div>
        <div className={s.metric}>
          <dt>{trf('近 {0} 天累计', [days])}</dt>
          <dd>{formatDuration(stats?.window_seconds)}</dd>
        </div>
        <div className={s.metric}>
          <dt>{tr('连续天数')}</dt>
          <dd>{trf('{0} 天', [safeSeconds(stats?.streak_days)])}</dd>
        </div>
        <div className={s.metric}>
          <dt>{tr('高峰时段')}</dt>
          <dd>{formatPeakHour(stats?.peak_hour)}</dd>
        </div>
      </dl>

      <div className={s.chart} role="img" aria-label={tr('近 30 天各时段阅读分布')}>
        <div className={s.bars}>
          {hourly.map((value, hour) => (
            <div key={hour} className={s.barColumn} data-testid="reading-hourly-bar" data-hour={hour}>
              <div
                className={s.bar}
                style={{ height: `${Math.max(3, (value / peakValue) * 100)}%` }}
                title={`${String(hour).padStart(2, '0')}:00 · ${formatDuration(value)}`}
              />
            </div>
          ))}
        </div>
        <div className={s.axis} aria-hidden>
          {[0, 6, 12, 18].map(hour => (
            <span key={hour} className={s.axisLabel} style={{ left: `${(hour / 24) * 100}%` }}>
              {hour}
            </span>
          ))}
        </div>
      </div>
    </section>
  )
}
