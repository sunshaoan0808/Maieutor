
import { useMemo, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, BarChart3, CalendarDays, ChevronLeft, ChevronRight, RefreshCcw } from 'lucide-react'
import { Button, Chip, Segmented } from '../../ui'
import { getLocale } from '../../i18n'
import { useAuthStore } from '../../stores/authStore'
import { usePageChrome } from '../../app/shell/shellStore'
import { usePomodoroStore } from '../../stores/pomodoroStore'
import { getFocusStudyEvidence, getFocusHistoryEvidence } from '../../services/pomodoroApi'
import { focusPeriodBounds, formatFocusMinutes, moveFocusPeriod, summarizeFocusEvidence, type FocusRange } from './focusStatsModel'
import {
  DEFAULT_SET_ID,
  filterEvidenceBySet,
  normalizeFocusTitle,
  readFocusSets,
  readFocusTasks,
  summarizeBySet,
} from './focusTodoSets'
import { FocusPieChart } from './FocusPieChart'
import s from './focusStats.module.css'

export function FocusStatsPage() {
  const navigate = useNavigate()
  const [params, setParams] = useSearchParams()
  const accountId = useAuthStore(state => state.user?.id)
  const [range, setRange] = useState<FocusRange>('day')
  const [selectedDay, setSelectedDay] = useState<string | null>(null)
  const [anchor, setAnchor] = useState<string | null>(null)
  const [pieGroupMode, setPieGroupMode] = useState<'task' | 'set'>('task')
  const en = getLocale() === 'en-US'
  const t = (zh: string, english: string) => en ? english : zh
  const pendingCount = usePomodoroStore(state => state.records.filter(r => r.synced !== true).length)

  const focusSets = useMemo(() => readFocusSets(accountId), [accountId])
  const focusTasks = useMemo(() => readFocusTasks(accountId), [accountId])
  const customSets = useMemo(() => focusSets.filter(x => x.id !== DEFAULT_SET_ID), [focusSets])
  const setParam = params.get('set') || 'all'
  const selectedSet = setParam === 'all' || focusSets.some(x => x.id === setParam) ? setParam : 'all'
  const selectSet = (nextSet: string) => {
    const next = new URLSearchParams(params)
    next.set('view', 'stats')
    if (nextSet === 'all') next.delete('set')
    else next.set('set', nextSet)
    setParams(next, { replace: true })
    setSelectedDay(null)
  }

  usePageChrome({ title: t('学习统计', 'Study statistics') })
  const evidence = useQuery({
    queryKey: ['focus', 'study-evidence', accountId, 31],
    queryFn: () => getFocusStudyEvidence(31),
    enabled: !!accountId,
    staleTime: 0,
    refetchOnWindowFocus: true,
    refetchInterval: 60_000,
  })
  const custom = range === 'all' || anchor !== null
  const historical = useQuery({
    queryKey: ['focus', 'study-evidence-history', accountId, range, anchor],
    queryFn: () => {
      if (range === 'all') return getFocusHistoryEvidence()
      const bounds = focusPeriodBounds(anchor!, range)
      return getFocusHistoryEvidence(bounds.first, bounds.last)
    },
    enabled: !!accountId && custom,
    staleTime: 0,
    refetchOnWindowFocus: true,
  })
  const activeQuery = custom ? historical : evidence
  const rawReport = activeQuery.data
  const report = useMemo(
    () => (rawReport ? filterEvidenceBySet(rawReport, selectedSet, focusTasks, focusSets) : undefined),
    [rawReport, selectedSet, focusTasks, focusSets],
  )
  const overview = useMemo(() => report ? summarizeFocusEvidence(report, range) : null, [report, range])
  const selectedDate = overview && selectedDay && selectedDay >= overview.from && selectedDay <= overview.to
    ? selectedDay : overview?.to ?? null
  const detail = useMemo(() =>
    report && selectedDate ? summarizeFocusEvidence(report, 'day', selectedDate) : null,
    [report, selectedDate],
  )
  const currentDay = evidence.data?.window.last_local_date ?? null
  const pieSlices = useMemo(() => {
    if (!overview) return { totalMinutes: 0, items: [] }
    if (selectedSet === 'all' && pieGroupMode === 'set' && report) {
      return summarizeBySet(report, range, anchor || currentDay || overview.to, focusTasks, focusSets, en)
    }
    return {
      totalMinutes: overview.minutes,
      items: overview.tasks.map(task => {
        const matched = focusTasks.find(item => normalizeFocusTitle(item.title) === normalizeFocusTitle(task.title))
        return {
          id: task.title,
          label: task.title,
          minutes: task.minutes,
          percent: task.percent,
          count: task.count,
          color: matched?.color ?? '',
        }
      }),
    }
  }, [overview, selectedSet, pieGroupMode, report, range, anchor, currentDay, focusTasks, focusSets, en])
  const mostMinutes = Math.max(1, ...(overview?.daily.map(d => d.minutes) ?? []))
  const rangeTitle = range === 'all' ? t('全部历史', 'All time') :
    anchor ? t('所选周期', 'Selected period') :
      range === 'day' ? t('今天', 'Today') : range === 'week' ? t('本周', 'This week') : t('本月', 'This month')
  const stepPeriod = (offset: number) => {
    const base = anchor || currentDay
    if (!base || range === 'all') return
    const next = moveFocusPeriod(base, range, offset)
    setAnchor(currentDay && next >= currentDay ? null : next)
    setSelectedDay(null)
  }

  return (
    <main className={s.page}>
      <header className={s.top}>
        <div>
          <p className={s.eyebrow}><BarChart3 size={15} /> {t('专注记录 · 汇总', 'Focus records · overview')}</p>
          <h1>{t('学习时长统计', 'Study time overview')}</h1>
          <p className={s.subtitle}>{t('查看每天学了什么、各项任务投入了多少时间，以及一周或一个月的学习节奏。',
            'See what you studied each day, where your time went, and your weekly or monthly rhythm.')}</p>
        </div>
        <Button variant="secondary" size="sm" onClick={() => navigate('/pomodoro')}>
          <ArrowLeft size={15} /> {t('返回番茄钟', 'Back to timer')}
        </Button>
      </header>

      <div className={s.switcher}>
        <Segmented
          size="sm"
          ariaLabel={t('学习统计周期', 'Study summary period')}
          value={range}
          onChange={(value) => { setRange(value as FocusRange); setSelectedDay(null); setAnchor(null) }}
          options={[
            { value: 'day', label: t('今天', 'Today') },
            { value: 'week', label: t('本周', 'This week') },
            { value: 'month', label: t('本月', 'This month') },
            { value: 'all', label: t('全部', 'All time') },
          ]}
        />
        {range !== 'all' && <div className={s.periodPicker}>
          <button aria-label="上一周期" type="button" onClick={() => stepPeriod(-1)}><ChevronLeft size={16}/></button>
          <input aria-label="选择统计日期" type="date" max={currentDay || undefined}
            value={anchor || currentDay || ''} onChange={e => { setAnchor(e.target.value || null); setSelectedDay(null) }} />
          <button aria-label="下一周期" type="button" disabled={!anchor} onClick={() => stepPeriod(1)}><ChevronRight size={16}/></button>
          {anchor && <button type="button" onClick={() => { setAnchor(null); setSelectedDay(null) }}>{t('回到本期', 'Current')}</button>}
        </div>}
        <span className={s.period}>
          <CalendarDays size={15} />
          {overview ? overview.from === overview.to ? overview.to : overview.from + ' — ' + overview.to : '…'}
        </span>
        <button type="button" className={s.refresh} onClick={() => void activeQuery.refetch()}
          disabled={activeQuery.isFetching || !accountId} aria-label={t('刷新统计', 'Refresh statistics')}>
          <RefreshCcw size={16} />
        </button>
      </div>

      {customSets.length > 0 && (
        <div className={s.setFilterRow} role="group" aria-label={t('按待办集筛选', 'Filter by todo collection')}>
          <span className={s.setFilterLabel}>{t('待办集范围', 'Collection')}</span>
          <Chip selected={selectedSet === 'all'} onClick={() => selectSet('all')}>
            {t('全部待办集', 'All collections')}
          </Chip>
          {focusSets.map(setItem => (
            <Chip key={setItem.id} selected={selectedSet === setItem.id} onClick={() => selectSet(setItem.id)}>
              {setItem.id === DEFAULT_SET_ID ? t('独立待办', 'Standalone') : setItem.name}
            </Chip>
          ))}
        </div>
      )}

      {!accountId ? <div className={s.state}>{t('登录后可查看已保存的学习统计。', 'Sign in to view your saved study records.')}</div> :
        activeQuery.isPending ? <div className={s.state}>{t('正在整理学习记录…', 'Loading study records…')}</div> :
        activeQuery.isError ? <div className={s.state} role="alert">
          {t('统计加载失败，请检查网络后重试。', 'Could not load statistics. Check your network and retry.')}
          <Button size="sm" onClick={() => void activeQuery.refetch()}>{t('重试', 'Retry')}</Button>
        </div> : overview && report && detail && (
          <>
            <div className={s.metrics}>
              <div className={s.metric}>
                <span>{rangeTitle + t('实际专注时长', ' measured time')}</span>
                <strong>{formatFocusMinutes(overview.minutes)}</strong>
                <small>{t('按已记录的实际时长汇总', 'Based on recorded actual time')}</small>
              </div>
              <div className={s.metric}>
                <span>{t('专注次数', 'Focus sessions')}</span>
                <strong>{overview.count}</strong>
                <small>{t('其中完成 ' + overview.completedCount + ' 次', overview.completedCount + ' finished')}</small>
              </div>
              <div className={s.metric}>
                <span>{t('学习日均时长', 'Average per active day')}</span>
                <strong>{formatFocusMinutes(overview.activeDays ? overview.minutes / overview.activeDays : 0)}</strong>
                <small>{t('按有学习记录的天数计算', 'Across days with recorded sessions')}</small>
              </div>
            </div>

            {(pendingCount > 0 || report.coverage.truncated || report.coverage.excluded_record_count > 0 || overview.missingDurationCount > 0) && (
              <div className={s.quality} role="note">
                {pendingCount > 0 && <p>{t('还有 ' + pendingCount + ' 条本地记录未同步，本页仅统计服务器已保存的数据。',
                  pendingCount + ' local sessions have not synced; this view uses server records only.')}</p>}
                {overview.missingDurationCount > 0 && <p>{t('本期 ' + overview.missingDurationCount + ' 次专注没有有效实际用时，次数已保留，但未加入总时长。',
                  overview.missingDurationCount + ' sessions lack measured time and are excluded from minutes.')}</p>}
                {report.coverage.excluded_record_count > 0 && <p>{t('当前范围有 ' + report.coverage.excluded_record_count + ' 条演示、未完成或时间不可靠的记录未纳入统计。',
                  report.coverage.excluded_record_count + ' demo, unfinished or unreliable records were excluded.')}</p>}
                {report.coverage.truncated && <p>{t('历史记录达到读取上限，当前统计可能不完整。', 'History was truncated; totals may be incomplete.')}</p>}
              </div>
            )}

            <div className={s.reportGrid}>
              <section className={s.card} aria-labelledby="focus-task-share">
                <div className={s.cardHead}>
                  <div className={s.cardHeadSplit}>
                    <div>
                      <h2 id="focus-task-share">{t('任务时长占比', 'Time by task')}</h2>
                      <p>{selectedSet === 'all' && pieGroupMode === 'set'
                        ? t('本周期各待办集占总专注时长的比例', 'Share of measured time by collection')
                        : t('本周期每项待办占总专注时长的比例', 'Share of measured time in this period')}</p>
                    </div>
                    {selectedSet === 'all' && customSets.length > 0 && (
                      <Segmented
                        size="sm"
                        ariaLabel={t('饼图统计维度', 'Pie chart grouping')}
                        value={pieGroupMode}
                        onChange={v => setPieGroupMode(v as 'task' | 'set')}
                        options={[
                          { value: 'task', label: t('按待办', 'By todo') },
                          { value: 'set', label: t('按待办集', 'By set') },
                        ]}
                      />
                    )}
                  </div>
                </div>
                <div className={s.pieBody}>
                  <FocusPieChart
                    en={en}
                    items={pieSlices.items}
                    totalMinutes={pieSlices.totalMinutes}
                  />
                </div>
              </section>

              <section className={s.card} aria-labelledby="focus-daily-trend">
                <div className={s.cardHead}>
                  <div>
                    <h2 id="focus-daily-trend">{range === 'day' ? t('当日学习', 'Day at a glance') : range === 'all' ? t('最近31天趋势', 'Last 31 days') : t('每日学习趋势', 'Daily study trend')}</h2>
                    <p>{range === 'day' ? t('今天的任务与学习记录', 'Tasks and sessions today') : t('点击柱子，可查看某一天学了哪些任务', 'Select a day to inspect its tasks')}</p>
                  </div>
                </div>
                {range !== 'day' && (
                  <div className={s.trendScroll}>
                    <div className={s.trend} role="group" aria-label={t('每日专注时长', 'Daily focus minutes')}>
                      {overview.daily.map(day => (
                        <button key={day.date} type="button" className={s.dayBar}
                          data-selected={selectedDate === day.date || undefined}
                          title={day.date + ' · ' + formatFocusMinutes(day.minutes)}
                          aria-label={day.date + ': ' + formatFocusMinutes(day.minutes)}
                          aria-pressed={selectedDate === day.date}
                          onClick={() => setSelectedDay(day.date)}>
                          <span className={s.barTrack}>
                            <span className={s.barValue} data-empty={day.minutes === 0 || undefined}
                              style={{ height: (day.minutes ? Math.max(6, day.minutes / mostMinutes * 100) : 3) + '%' }} />
                          </span>
                          <span className={s.dayLabel}>{day.date.slice(-2)}</span>
                        </button>
                      ))}
                    </div>
                  </div>
                )}
                <div className={s.dayDetail}>
                  <div className={s.detailHead}>
                    <strong>{selectedDate}{selectedDate === currentDay ? t(' · 今天', ' · Today') : ''}</strong>
                    <span>{formatFocusMinutes(detail.minutes)} · {detail.count} {t('次', 'sessions')}</span>
                  </div>
                  {detail.tasks.length === 0 ? <p className={s.empty}>{t('这一天还没有可统计的学习任务。', 'No study tasks recorded for this day.')}</p> : (
                    <ul className={s.detailList}>
                      {detail.tasks.map(task => (
                        <li key={task.title}>
                          <span title={task.title}>{task.title}</span>
                          <b>{formatFocusMinutes(task.minutes)}</b>
                          <small>{task.percent.toFixed(1)}%</small>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              </section>
            </div>

            <section className={s.card} aria-labelledby="focus-hour-distribution">
              <div className={s.cardHead}>
                <h2 id="focus-hour-distribution">{t('学习时段分布', 'Study time of day')}</h2>
                <p>{t('根据专注结束时间统计每小时的记录次数；并非学习效率或能力评分。',
                  'Counts session ending hours, not productivity or ability.')}</p>
              </div>
              <div className={s.hourGrid} role="list" aria-label="24小时专注记录分布">
                {overview.hourCounts.map((count, hour) => {
                  const maximum = Math.max(1, ...overview.hourCounts)
                  return <div key={hour} className={s.hourCell} role="listitem"
                    title={String(hour).padStart(2, '0') + ':00 — ' + count + ' 次'}>
                    <span className={s.hourTile} style={{ opacity: 0.12 + 0.88 * count / maximum }} />
                    <small>{String(hour).padStart(2, '0')}</small>
                    <b>{count}</b>
                  </div>
                })}
              </div>
            </section>

            <p className={s.footnote}>
              {t('数据来源：番茄钟历史记录。按 ', 'Source: saved focus sessions, grouped by ')}
              {report.time_zone}
              {t(' 时区的结束日期归档。总时长仅使用实际记录的分钟数，不以计划时长代替。',
                '. Minutes use measured actual time, never scheduled duration.')}
              {' '}
              {t('“学习任务”仅代表已记录的专注活动，未启动番茄钟的学习不包含在内。',
                'Study without a recorded focus session is not included.')}
            </p>
          </>
        )}
    </main>
  )
}
