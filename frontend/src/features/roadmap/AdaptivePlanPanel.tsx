import { useEffect, useMemo, useRef, useState } from 'react'
import { ArrowLeft, CalendarClock, CheckCircle2, ChevronDown, Clock3, RefreshCcw, Settings2 } from 'lucide-react'
import { Button, Checkbox, Input, Notice, toast } from '../../ui'
import { getApiErrorMessage } from '../../services/apiClient'
import {
  addManualStudyTime,
  confirmAdaptivePlan,
  getAdaptivePlan,
  getLearningAvailability,
  setLearningDayOverride,
  updateLearningAvailability,
  type AdaptivePlan,
  type LearningAvailability,
} from '../../services/adaptiveLearningApi'
import type { LearningRoadmap } from '../../services/learningRoadmapApi'
import { tr } from '../../i18n'
import s from './roadmap.module.css'

const WEEKDAYS = [
  ['0', '周一'], ['1', '周二'], ['2', '周三'], ['3', '周四'],
  ['4', '周五'], ['5', '周六'], ['6', '周日'],
] as const

function numberText(value: number | null | undefined) {
  return value == null ? '—' : String(Math.round(value))
}

function localToday() {
  const now = new Date()
  const y = now.getFullYear()
  const m = String(now.getMonth() + 1).padStart(2, '0')
  const d = String(now.getDate()).padStart(2, '0')
  return `${y}-${m}-${d}`
}

export function AdaptivePlanPanel({
  roadmap,
  onTasksChanged,
}: {
  roadmap: LearningRoadmap
  onTasksChanged: () => Promise<unknown> | unknown
}) {
  const goal = roadmap.goal
  const [availability, setAvailability] = useState<LearningAvailability | null>(null)
  const [plan, setPlan] = useState<AdaptivePlan | null>(null)
  const [busy, setBusy] = useState(false)
  const [initialLoading, setInitialLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [scheduleOpen, setScheduleOpen] = useState(false)
  const [defaultMinutes, setDefaultMinutes] = useState('120')
  const [timeZone, setTimeZone] = useState('UTC')
  const [weekdayMinutes, setWeekdayMinutes] = useState<Record<string, string>>({})
  const [autoShift, setAutoShift] = useState(false)
  const [overrideDate, setOverrideDate] = useState(localToday())
  const [overrideMinutes, setOverrideMinutes] = useState('')
  const [manualDate, setManualDate] = useState(localToday())
  const [manualMinutes, setManualMinutes] = useState('')
  const [manualNote, setManualNote] = useState('')
  const refreshSeqRef = useRef(0)

  const syncForm = (value: LearningAvailability) => {
    setDefaultMinutes(String(value.default_minutes))
    setTimeZone(value.time_zone)
    setWeekdayMinutes(Object.fromEntries(
      WEEKDAYS.map(([key]) => [key, value.weekday_minutes[key] == null ? '' : String(value.weekday_minutes[key])]),
    ))
    setAutoShift(value.auto_shift_unlocked)
  }

  const refresh = async () => {
    if (!goal || !roadmap.confirmed) return
    const seq = ++refreshSeqRef.current
    setInitialLoading(true)
    setError(null)
    try {
      const [nextAvailability, nextPlan] = await Promise.all([
        getLearningAvailability(goal.id),
        getAdaptivePlan(goal.id, { days: 7 }),
      ])
      if (seq !== refreshSeqRef.current) return
      setAvailability(nextAvailability)
      setPlan(nextPlan)
      syncForm(nextAvailability)
    } catch (err) {
      if (seq !== refreshSeqRef.current) return
      setError(getApiErrorMessage(err, tr('执行计划暂时不可用，请稍后重试。')))
    } finally {
      if (seq === refreshSeqRef.current) setInitialLoading(false)
    }
  }

  useEffect(() => {
    refreshSeqRef.current += 1
    setAvailability(null)
    setPlan(null)
    setError(null)
    setSettingsOpen(false)
    setInitialLoading(false)
    if (goal && roadmap.confirmed) void refresh()
    return () => {
      refreshSeqRef.current += 1
    }
    // goal identity / confirmed route version is the refresh boundary.
  }, [goal?.id, roadmap.confirmed, roadmap.active_version?.id])

  const override = useMemo(
    () => availability?.date_overrides?.find(item => item.local_date === overrideDate),
    [availability, overrideDate],
  )
  const missedRoadmapTaskCount = plan?.changes.move_tasks.filter(
    change => change.from_date != null && change.from_date < plan.from,
  ).length ?? 0

  const saveAvailability = async () => {
    if (!goal || !availability) return
    const parsedDefault = Number(defaultMinutes)
    if (!Number.isFinite(parsedDefault) || parsedDefault < 0 || parsedDefault > 1440) {
      setError(tr('默认每日时间必须在 0–1440 分钟之间。'))
      return
    }
    const weekdays: Record<string, number> = {}
    for (const [key] of WEEKDAYS) {
      const raw = weekdayMinutes[key]?.trim()
      if (!raw) continue
      const parsed = Number(raw)
      if (!Number.isFinite(parsed) || parsed < 0 || parsed > 1440) {
        setError(tr('每周各日时间必须在 0–1440 分钟之间，留空表示沿用默认值。'))
        return
      }
      weekdays[key] = parsed
    }
    setBusy(true)
    setError(null)
    try {
      const saved = await updateLearningAvailability(goal.id, {
        time_zone: timeZone,
        default_minutes: parsedDefault,
        weekday_minutes: weekdays,
        auto_shift_unlocked: autoShift,
        expected_revision: availability.revision,
      })
      const next = await getLearningAvailability(goal.id)
      setAvailability({ ...saved, date_overrides: next.date_overrides })
      syncForm({ ...saved, date_overrides: next.date_overrides })
      setPlan(await getAdaptivePlan(goal.id, { days: 7 }))
      toast.success(tr('学习时间预算已保存'))
    } catch (err) {
      setError(getApiErrorMessage(err, tr('保存学习时间失败，请刷新后重试。')))
    } finally {
      setBusy(false)
    }
  }

  const saveOverride = async (clear = false) => {
    if (!goal || !availability || !overrideDate) return
    const parsed = clear ? null : Number(overrideMinutes)
    if (!clear && (!Number.isFinite(parsed) || parsed! < 0 || parsed! > 1440)) {
      setError(tr('单日时间必须在 0–1440 分钟之间。'))
      return
    }
    setBusy(true)
    setError(null)
    try {
      await setLearningDayOverride(goal.id, overrideDate, {
        available_minutes: parsed,
        expected_revision: override?.revision ?? 0,
      })
      const next = await getLearningAvailability(goal.id)
      setAvailability(next)
      syncForm(next)
      setPlan(await getAdaptivePlan(goal.id, { days: 7 }))
      setOverrideMinutes('')
      toast.success(clear ? tr('已恢复当天默认时间') : tr('当天学习时间已覆盖'))
    } catch (err) {
      setError(getApiErrorMessage(err, tr('保存单日时间失败，请刷新后重试。')))
    } finally {
      setBusy(false)
    }
  }

  const confirmPlan = async () => {
    if (!goal || !plan) return
    setBusy(true)
    setError(null)
    try {
      const result = await confirmAdaptivePlan(goal.id, {
        from: plan.from,
        days: plan.days,
        preview_hash: plan.preview_hash,
        auto_shift_unlocked: autoShift,
      })
      await onTasksChanged()
      await refresh()
      toast.success(
        result.created_tasks.length || result.moved_tasks.length
          ? tr('执行计划已确认并写入任务')
          : tr('自适应日程已启用'),
      )
    } catch (err) {
      setError(getApiErrorMessage(err, tr('确认执行计划失败，请刷新预览后重试。')))
    } finally {
      setBusy(false)
    }
  }

  const addManual = async () => {
    if (!goal) return
    const parsed = Number(manualMinutes)
    if (!manualDate || !Number.isFinite(parsed) || parsed <= 0 || parsed > 1440) {
      setError(tr('补记时间必须填写日期和 1–1440 分钟。'))
      return
    }
    setBusy(true)
    setError(null)
    try {
      await addManualStudyTime({
        goal_id: goal.id,
        local_date: manualDate,
        minutes: parsed,
        note: manualNote || null,
      })
      setManualMinutes('')
      setManualNote('')
      await refresh()
      toast.success(tr('实际学习时间已补记'))
    } catch (err) {
      setError(getApiErrorMessage(err, tr('补记失败，请检查是否与已有计时重复。')))
    } finally {
      setBusy(false)
    }
  }

  if (!goal) return null

  if (!roadmap.confirmed) {
    return (
      <section className={s.executionCard}>
        <div className={s.executionTitle}>
          <Clock3 size={17} aria-hidden="true" />
          <div>
            <strong>{tr('执行节奏')}</strong>
            <span>{tr('先确认 Stage A 正式路线，再根据每天实际时间动态排程。')}</span>
          </div>
        </div>
      </section>
    )
  }

  if (settingsOpen) {
    return (
      <section className={s.executionCard} aria-label={tr('学习时间与临时覆盖')} data-subview="settings">
        <div className={s.executionHeader}>
          <div className={s.executionTitle}>
            <Settings2 size={18} aria-hidden="true" />
            <div>
              <strong>{tr('学习时间与临时覆盖')}</strong>
              <span>{tr('默认预算是长期基线；某一天的 60/240 分钟只覆盖当天。')}</span>
            </div>
          </div>
          <div className={s.executionActions}>
            <Button size="sm" variant="ghost" disabled={busy} onClick={() => setSettingsOpen(false)}>
              <ArrowLeft size={14} aria-hidden="true" /> {tr('返回执行节奏')}
            </Button>
          </div>
        </div>

        {error && <Notice tone="danger">{error}</Notice>}

        <div className={s.availabilityForm}>
          <div className={s.availabilityGrid}>
            <label>
              <span>{tr('默认每天')}</span>
              <Input type="number" min={0} max={1440} value={defaultMinutes} onChange={event => setDefaultMinutes(event.target.value)} suffix="min" />
            </label>
            <label>
              <span>{tr('时区')}</span>
              <Input value={timeZone} onChange={event => setTimeZone(event.target.value)} placeholder="Asia/Shanghai" />
            </label>
          </div>

          <div className={s.weekdayBudget}>
            <strong>{tr('按星期覆盖（留空 = 默认）')}</strong>
            <div>
              {WEEKDAYS.map(([key, label]) => (
                <label key={key}>
                  <span>{tr(label)}</span>
                  <Input
                    type="number" min={0} max={1440}
                    value={weekdayMinutes[key] ?? ''}
                    onChange={event => setWeekdayMinutes(current => ({ ...current, [key]: event.target.value }))}
                    placeholder={defaultMinutes}
                  />
                </label>
              ))}
            </div>
          </div>
          <Button size="sm" variant="secondary" disabled={busy || !availability} onClick={() => void saveAvailability()}>
            {tr('保存长期时间预算')}
          </Button>

          <div className={s.settingsDivider} />

          <section className={s.overrideRow} aria-label={tr('临时覆盖某一天')}>
            <div className={s.scheduleHeading}>
              <strong>{tr('临时覆盖某一天')}</strong>
              <small>{tr('0 分钟代表休息日；不会修改默认每天时间。')}</small>
            </div>
            <div className={s.scheduleFields}>
              <label className={s.scheduleField}>
                <span>{tr('日期')}</span>
                <Input wrapperClassName={s.scheduleControl} type="date" value={overrideDate} onChange={event => {
                  setOverrideDate(event.target.value)
                  const found = availability?.date_overrides?.find(item => item.local_date === event.target.value)
                  setOverrideMinutes(found ? String(found.available_minutes) : '')
                }} />
              </label>
              <label className={s.scheduleField}>
                <span>{tr('可用时间')}</span>
                <Input wrapperClassName={s.scheduleControl} type="number" min={0} max={1440} value={overrideMinutes}
                  onChange={event => setOverrideMinutes(event.target.value)} placeholder="60" suffix="min" />
              </label>
              <div className={s.scheduleActions}>
                <Button size="sm" variant="secondary" disabled={busy || !overrideMinutes} onClick={() => void saveOverride(false)}>
                  {tr('覆盖当天')}
                </Button>
                {override && (
                  <Button size="sm" variant="ghost" disabled={busy} onClick={() => void saveOverride(true)}>
                    {tr('恢复默认')}
                  </Button>
                )}
              </div>
            </div>
          </section>

          <div className={s.settingsDivider} />

          <section className={s.manualTimeRow} aria-label={tr('补记没有开计时器的实际学习时间')}>
            <div className={s.scheduleHeading}>
              <strong>{tr('补记没有开计时器的实际学习时间')}</strong>
              <small>{tr('如果当天已有番茄钟，系统会要求更精确的起止时间，避免重复累计。')}</small>
            </div>
            <div className={[s.scheduleFields, s.manualFields].join(' ')}>
              <label className={s.scheduleField}>
                <span>{tr('日期')}</span>
                <Input wrapperClassName={s.scheduleControl} type="date" value={manualDate} onChange={event => setManualDate(event.target.value)} />
              </label>
              <label className={s.scheduleField}>
                <span>{tr('学习时长')}</span>
                <Input wrapperClassName={s.scheduleControl} type="number" min={1} max={1440} value={manualMinutes}
                  onChange={event => setManualMinutes(event.target.value)} placeholder="45" suffix="min" />
              </label>
              <label className={s.scheduleField}>
                <span>{tr('备注')}</span>
                <Input wrapperClassName={s.scheduleControl} value={manualNote} onChange={event => setManualNote(event.target.value)}
                  placeholder={tr('可选备注')} />
              </label>
              <div className={s.scheduleActions}>
                <Button size="sm" variant="secondary" disabled={busy || !manualMinutes} onClick={() => void addManual()}>
                  {tr('补记实际时间')}
                </Button>
              </div>
            </div>
          </section>
        </div>
      </section>
    )
  }

  return (
    <section className={s.executionCard} aria-label={tr('自适应执行计划')}>
      <div className={s.executionHeader}>
        <div className={s.executionTitle}>
          <CalendarClock size={18} aria-hidden="true" />
          <div>
            <strong>{tr('执行节奏')}</strong>
            <span>
              {availability?.planning_mode === 'adaptive'
                ? tr('自适应日程已启用')
                : tr('先预览，确认后才会写入或移动路线任务')}
            </span>
          </div>
        </div>
        <div className={s.executionActions}>
          <Button size="sm" variant="secondary" onClick={() => setSettingsOpen(true)}>
            <Settings2 size={14} aria-hidden="true" /> {tr('设置学习时间')}
          </Button>
          <Button size="sm" variant="ghost" disabled={initialLoading || busy} onClick={() => void refresh()}>
            <RefreshCcw size={14} aria-hidden="true" /> {tr('刷新计划')}
          </Button>
        </div>
      </div>

      {error && <Notice tone="danger">{error}</Notice>}
      {initialLoading && !plan ? (
        <div className={s.executionLoading}>{tr('正在根据预算、实际投入和未完成任务计算…')}</div>
      ) : plan ? (
        <>
          <div className={s.executionFocus}>
            <div className={s.executionToday}>
              <span>{tr('今日学习时间')}</span>
              <strong>{numberText(plan.today.actual_minutes)} <small>/ {numberText(plan.today.budget_minutes)} min</small></strong>
              <progress value={plan.today.actual_minutes} max={Math.max(plan.today.budget_minutes ?? 0, 1)} aria-label={tr('今日学习时间进度')}/>
            </div>
            <div className={s.executionNext}>
              <span>{tr('下一项计划任务')}</span>
              <strong>{plan.next_action?.title ?? tr('当前窗口没有可安排的路线任务')}</strong>
              {plan.next_action && <small>{plan.next_action.local_date} · {plan.next_action.block_minutes == null ? tr('耗时待估') : `${plan.next_action.block_minutes} min`}</small>}
            </div>
            <button type="button" className={s.scheduleToggle} aria-expanded={scheduleOpen} onClick={() => setScheduleOpen(value => !value)}>
              {scheduleOpen ? tr('收起详细计划') : tr('查看 7 天计划')} <ChevronDown size={15} aria-hidden="true"/>
            </button>
          </div>
          {scheduleOpen && <>
          <div className={s.executionStats}>
            <div><span>{tr('今日预算')}</span><strong>{numberText(plan.today.budget_minutes)}<small> min</small></strong></div>
            <div><span>{tr('实际投入')}</span><strong>{numberText(plan.today.actual_minutes)}<small> min</small></strong></div>
            <div><span>{tr('剩余可用')}</span><strong>{numberText(plan.today.remaining_capacity_minutes)}<small> min</small></strong></div>
            <div><span>{tr('计划后未分配')}</span><strong>{numberText(plan.today.unallocated_after_plan_minutes)}<small> min</small></strong></div>
          </div>

          <div className={s.executionSummary}>
            <div>
              <span>{tr('下一步')}</span>
              <strong>{plan.next_action?.title ?? tr('当前窗口没有可安排的路线任务')}</strong>
              {plan.next_action && <small>
                {plan.next_action.local_date} · {plan.next_action.block_minutes == null
                  ? tr('复习耗时待估')
                  : `${plan.next_action.block_minutes} min`}
              </small>}
            </div>
            <div>
              <span>{tr('预计完成')}</span>
              <strong>{plan.eta.estimated_finish_date ?? tr('暂无法精确预测')}</strong>
              <small>{plan.eta.reason ?? tr('依据剩余工时与当前可用时间估算')}</small>
            </div>
            <div>
              <span>{tr('当前目标到期复习')}</span>
              <strong>{plan.goal_review_due_count}</strong>
              <small>{tr('只提示数量，不改写复习到期日')}</small>
            </div>
          </div>
          </>}

          {(missedRoadmapTaskCount > 0 || plan.eta.deadline_risk) && (
            <div className={s.executionCallouts}>
              {missedRoadmapTaskCount > 0 && (
                <p className={s.executionCallout}>
                  {tr('有')} {missedRoadmapTaskCount} {tr('项此前未完成的路线任务。系统会优先接着学习这些内容，再安排后续课程；确认计划后才更新任务日期。')}
                </p>
              )}
              {plan.eta.deadline_risk && (
                <p className={`${s.executionCallout} ${s.executionCalloutWarn}`}>
                  {tr('按当前可用时间，目标截止日存在风险；系统不会擅自降低目标或修改长期方向。')}
                </p>
              )}
            </div>
          )}

          {scheduleOpen && <>
          <div className={s.adaptiveDays} aria-label={tr('未来 7 天执行预览')}>
            {plan.daily.map(day => (
              <div className={s.adaptiveDay} key={day.local_date}>
                <div className={s.adaptiveDayHead}>
                  <strong>{day.local_date.slice(5)}</strong>
                  <span>{day.actual_minutes}/{day.capacity_minutes} min</span>
                </div>
                <small>
                  {tr('已安排')} {day.planned_minutes} min · {tr('未分配')} {day.remaining_capacity_minutes} min
                </small>
                <div className={s.adaptiveBlocks}>
                  {day.blocks.length ? day.blocks.map((block, index) => (
                    <div key={`${block.task_id ?? block.virtual_key ?? block.title}-${index}`} className={s.adaptiveBlock}>
                      <span>{block.title}</span>
                      <strong>{block.block_minutes == null
                        ? block.kind === 'due_review' ? tr('复习耗时待估') : tr('待重估')
                        : `${block.block_minutes} min`}</strong>
                      {block.kind === 'due_review'
                        ? <small>{tr('到期复习优先，不改写复习日期')}</small>
                        : !block.movable && <small>{tr('已锁定/用户任务')}</small>}
                    </div>
                  )) : <span className={s.adaptiveEmpty}>{day.capacity_minutes === 0 ? tr('休息日') : tr('暂无任务块')}</span>}
                </div>
              </div>
            ))}
          </div>

          <div className={s.executionFooter}>
            <Checkbox
              checked={autoShift}
              onCheckedChange={setAutoShift}
              label={tr('以后根据实际投入自动移动未锁定的路线任务日期')}
            />
            <Button size="sm" variant="primary" disabled={busy} onClick={() => void confirmPlan()}>
              <CheckCircle2 size={14} aria-hidden="true" />
              {availability?.planning_mode === 'adaptive' ? tr('确认当前调整') : tr('确认 7 天计划并启用')}
            </Button>
          </div>
          <p className={s.executionFinePrint}>
            {tr('时间只影响排程：不会因为学了 60/240 分钟就自动完成任务，也不会改变知识掌握度。')}
            {' '}
            {plan.estimate_model.learn?.sample_count >= 3
              ? tr('同类完成样本已达到 3 个，后续新任务使用实际时长中位数估时。')
              : tr('同类完成样本不足 3 个时，继续使用保守初始工时，不根据一两次偶然值改估时。')}
          </p>
          </>}
        </>
      ) : null}
    </section>
  )
}
