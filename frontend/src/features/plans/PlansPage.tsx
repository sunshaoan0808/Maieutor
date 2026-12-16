import { Suspense, lazy, useEffect, useMemo, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { CalendarDays, CalendarRange, Check, Layers, Sparkles } from 'lucide-react'
import { Button, Checkbox, Notice, ProgressBar, ProgressRing, Skeleton, Textarea, toast } from '../../ui'
import {
  generatePeriodPlan,
  getPeriodOverview,
  type PlanScope,
} from '../../services/planApi'
import { generateDailyPlan } from '../../services/learningApi'
import { confirmCoachNudgeDraft, getCoachNudgeDraft } from '../../services/coachApi'
import { getTodayPrimaryAction, type TodayRollingBrief } from '../../services/todayApi'
import { useAuthStore } from '../../stores/authStore'
import { getApiErrorMessage } from '../../services/apiClient'
import { usePageChrome } from '../../app/shell/shellStore'
import { formatMonth, localDay } from '../../lib/dates'
import { tr, trf } from '../../i18n'
import {
  dayTitle,
  formatDateRange,
  formatWeekHeading,
  isMonthKey,
  isPlainDay,
  isWeekKey,
  isoWeekBounds,
  isoWeekKeyForDay,
  mergeGenerated,
  monthBounds,
  previewOf,
  primaryMonthForWeek,
  statsOf,
} from './planModel'
import { usePlanDoc } from './usePlanDoc'
import { dayPlanContents } from './planTaskSource'
import { useOfflineGoalTasks, type OfflineGoalTaskItem } from '../../hooks/useOfflineGoalTasks'
import { EvalDialog } from '../learning/EvalDialog'
import { requiresTaskEvaluation } from '../learning/taskEvaluation'
import { syncEngine } from '../../sync/SyncEngine'
import { PlanRail, type DayCellMeta } from './PlanRail'
import { AiAttributionBanner, NorthStarStrip, type AiAttributionInfo } from './PlanContextStrip'
import s from './plans.module.css'

const MarkdownLiveEditor = lazy(() =>
  import('../../ui/MarkdownLiveEditor').then(m => ({ default: m.MarkdownLiveEditor })),
)

function parseScope(raw: string | null): PlanScope {
  if (raw === 'month' || raw === 'week' || raw === 'day') return raw
  return 'day'
}

export function resolveMatchingRollingBrief(
  brief: TodayRollingBrief | null | undefined,
  scope: PlanScope,
  activeDocKey: string,
  today: string,
): { text: string; version: string; studyDate: string } | null {
  if (!brief) return null
  const todayMonth = today.slice(0, 7)
  const todayWeek = isoWeekKeyForDay(today)
  const isCurrent =
    (scope === 'day' && activeDocKey === today) ||
    (scope === 'week' && activeDocKey === todayWeek) ||
    (scope === 'month' && activeDocKey === todayMonth)
  if (!isCurrent) return null

  const studyDate = (brief.study_date || '').trim()
  if (studyDate) {
    if (scope === 'day' && studyDate !== activeDocKey) return null
    if (scope === 'week' && isoWeekKeyForDay(studyDate) !== activeDocKey) return null
    if (scope === 'month' && studyDate.slice(0, 7) !== activeDocKey) return null
  }

  const rawText =
    scope === 'month'
      ? brief.month
      : scope === 'week'
        ? brief.week
        : brief.day || brief.focus
  const text = (rawText || '').trim()
  if (!text) return null
  return { text, version: brief.version || 'v0', studyDate: studyDate || today }
}

export function GoalWindows({ budget, goalId }: { budget?: TodayRollingBrief['budget']; goalId: number | null }) {
  if (!budget || !('shared_free_minutes' in budget) || !('allocated_minutes' in budget)) return null
  const allocations = goalId == null && Array.isArray(budget.allocations) ? budget.allocations : [budget]
  return (
    <div aria-label={tr('今日各目标时间')}>
      {typeof budget.shared_free_minutes === 'number' && (
        <small>{trf('扣除已用时间和固定安排后，今日共享 {0} 分钟', [budget.shared_free_minutes])}</small>
      )}
      {allocations.map(item => (
        <p key={item.goal_id}>
          <strong>{item.goal_title || tr('当前目标')}</strong>
          {typeof item.allocated_minutes === 'number' ? trf(' · 可另排 {0} 分钟', [item.allocated_minutes]) : ''}
          {item.next_step ? ` · ${item.next_step}` : ''}
        </p>
      ))}
    </div>
  )
}

export function PlansPage() {
  const qc = useQueryClient()
  const userId = useAuthStore(st => st.user?.id)
  const [params, setParams] = useSearchParams()
  const today = localDay()
  const todayMonth = today.slice(0, 7)
  const todayWeek = useMemo(() => isoWeekKeyForDay(today), [today])

  const scope = parseScope(params.get('scope'))
  const day = isPlainDay(params.get('date')) ? params.get('date')! : today
  const rawPeriod = params.get('period')

  const activeMonthKey = useMemo(() => {
    if (scope === 'month' && isMonthKey(rawPeriod)) return rawPeriod
    if (scope === 'week' && isWeekKey(rawPeriod)) return primaryMonthForWeek(rawPeriod)
    return day.slice(0, 7)
  }, [scope, rawPeriod, day])

  const activeWeekKey = useMemo(() => {
    if (scope === 'week' && isWeekKey(rawPeriod)) return rawPeriod
    return isoWeekKeyForDay(day)
  }, [scope, rawPeriod, day])

  const activeDocKey = scope === 'month' ? activeMonthKey : scope === 'week' ? activeWeekKey : day
  const docOwnerMonth = scope === 'month' ? activeMonthKey : scope === 'week' ? primaryMonthForWeek(activeWeekKey) : day.slice(0, 7)

  const handledBriefStorageKey = `maieutor:plan-brief-handled:${userId ?? 'anon'}`
  const [month, setMonth] = useState(docOwnerMonth)
  const [railOpen, setRailOpen] = useState(false)
  const [generating, setGenerating] = useState(false)
  const [scrolled, setScrolled] = useState(false)
  const [attribution, setAttribution] = useState<AiAttributionInfo | null>(null)
  const [dismissedBriefKeys, setDismissedBriefKeys] = useState<Record<string, boolean>>(() => {
    try {
      const raw = localStorage.getItem(handledBriefStorageKey)
      const parsed = raw ? JSON.parse(raw) : null
      return parsed && typeof parsed === 'object' ? (parsed as Record<string, boolean>) : {}
    } catch {
      return {}
    }
  })
  const [selectedCandidateIds, setSelectedCandidateIds] = useState<Record<string, boolean>>({})
  const scrollRef = useRef<HTMLDivElement | null>(null)
  const activeTargetId = `${scope}:${activeDocKey}`

  useEffect(() => {
    try {
      const raw = localStorage.getItem(handledBriefStorageKey)
      const parsed = raw ? JSON.parse(raw) : null
      setDismissedBriefKeys(parsed && typeof parsed === 'object' ? (parsed as Record<string, boolean>) : {})
    } catch {
      setDismissedBriefKeys({})
    }
  }, [handledBriefStorageKey])

  // Reset scroll glass & dismiss stale AI attribution when switching period.
  useEffect(() => {
    setScrolled(false)
    scrollRef.current?.scrollTo?.({ top: 0 })
    setAttribution(prev => (prev && `${prev.scope}:${prev.key}` === activeTargetId ? prev : null))
  }, [activeTargetId])

  // Keep visible calendar month aligned when navigating via day/month changes.
  useEffect(() => {
    if (scope === 'day') {
      setMonth(day.slice(0, 7))
    } else if (scope === 'month') {
      setMonth(activeMonthKey)
    } else if (scope === 'week') {
      // Only shift calendar month if the active week does not overlap the current visible month.
      const bounds = isoWeekBounds(activeWeekKey)
      setMonth(prev => {
        if (!bounds) return primaryMonthForWeek(activeWeekKey)
        const mBounds = monthBounds(prev)
        const overlaps = bounds.start <= mBounds.end && bounds.end >= mBounds.start
        return overlaps ? prev : primaryMonthForWeek(activeWeekKey)
      })
    }
  }, [scope, day, activeMonthKey, activeWeekKey])

  const overviewQuery = useQuery({
    queryKey: ['plans', 'overview', month],
    queryFn: () => getPeriodOverview(month),
    staleTime: 30_000,
  })

  const sameMonthAsOverview = docOwnerMonth === month
  const docOverviewQuery = useQuery({
    queryKey: ['plans', 'overview', docOwnerMonth],
    queryFn: () => getPeriodOverview(docOwnerMonth),
    enabled: !sameMonthAsOverview,
    staleTime: 30_000,
  })

  const activeOverview = sameMonthAsOverview
    ? overviewQuery.data
    : (docOverviewQuery.data ?? overviewQuery.data)

  const serverPlan = useMemo(() => {
    if (!activeOverview) return undefined
    if (scope === 'month') {
      if (activeOverview.month_plan.period_key === activeMonthKey) {
        return { content: activeOverview.month_plan.content, version: activeOverview.month_plan.version }
      }
      const match = activeOverview.recent_months.find(m => m.period_key === activeMonthKey)
      return match ? { content: match.content, version: match.version } : undefined
    }
    if (scope === 'week') {
      const fromVisible = overviewQuery.data?.weeks.find(w => w.period_key === activeWeekKey)
      const match = fromVisible ?? activeOverview.weeks.find(w => w.period_key === activeWeekKey)
      return match ? { content: match.content, version: match.version } : undefined
    }
    const dayMatch = activeOverview.days.find(d => d.date === day)
    return dayMatch ? { content: dayMatch.content, version: dayMatch.version } : undefined
  }, [activeOverview, overviewQuery.data, scope, activeMonthKey, activeWeekKey, day])

  const activeQuery = sameMonthAsOverview ? overviewQuery : docOverviewQuery
  const loadingDoc = activeQuery.isLoading
  const docError = activeQuery.isError

  const isCurrentPeriod =
    (scope === 'day' && day === today) ||
    (scope === 'week' && activeWeekKey === todayWeek) ||
    (scope === 'month' && activeMonthKey === todayMonth)

  // Read-only rolling_brief projection from the shared learning focus decision (G3 · D13).
  // Cached by owner, period scope & key; aggregates all active goals automatically without manual selection.
  const rollingBriefQuery = useQuery({
    queryKey: ['plans', 'rolling-brief', userId ?? 'anon', 'auto', scope, activeDocKey, serverPlan?.version],
    queryFn: async () => {
      try {
        const res = await getTodayPrimaryAction(undefined, { quiet: true })
        return res?.rolling_brief ?? null
      } catch {
        return null
      }
    },
    enabled: isCurrentPeriod && !loadingDoc && !docError,
    staleTime: 60_000,
    retry: false,
  })

  const matchingRollingBrief = useMemo(
    () => resolveMatchingRollingBrief(rollingBriefQuery.data, scope, activeDocKey, today),
    [rollingBriefQuery.data, scope, activeDocKey, today],
  )
  const currentBudget = rollingBriefQuery.data?.budget
  const rollingBriefDismissKey = matchingRollingBrief
    ? `${userId ?? 'anon'}:${scope}:${activeDocKey}:${matchingRollingBrief.version}`
    : null
  const showRollingBrief = Boolean(
    matchingRollingBrief && rollingBriefDismissKey && !dismissedBriefKeys[rollingBriefDismissKey],
  )
  const rollingCandidates = useMemo(() => {
    if (!matchingRollingBrief) return [] as Array<{ id: string; text: string; meta?: string }>
    const items: Array<{ id: string; text: string; meta?: string }> = []
    const seen: string[] = []
    const addItem = (id: string, raw: string | null | undefined, meta?: string) => {
      const clean = (raw || '').replace(/<!--.*?-->/gs, '').replace(/\s+/g, ' ').trim()
      if (!clean) return
      const low = clean.toLowerCase()
      if (seen.some(s => s === low || s.includes(low) || low.includes(s))) return
      seen.push(low)
      items.push({ id, text: clean, meta })
    }
    const primaryMinutes =
      rollingBriefQuery.data?.estimated_minutes
      ?? (currentBudget && typeof currentBudget.allocated_minutes === 'number' ? currentBudget.allocated_minutes : undefined)
    addItem(
      'primary',
      matchingRollingBrief.text,
      typeof primaryMinutes === 'number' && primaryMinutes > 0 ? trf('约 {0} 分钟', [primaryMinutes]) : undefined,
    )
    if (scope === 'day' && currentBudget && Array.isArray(currentBudget.allocations)) {
      for (const alloc of currentBudget.allocations as Array<Record<string, unknown>>) {
        const goalTitle = typeof alloc.goal_title === 'string' ? alloc.goal_title.trim() : ''
        const nextStep = typeof alloc.next_step === 'string' ? alloc.next_step.trim() : ''
        const mins = typeof alloc.allocated_minutes === 'number' && alloc.allocated_minutes > 0 ? alloc.allocated_minutes : undefined
        const text = nextStep
          ? (goalTitle && !nextStep.includes(goalTitle) ? `${nextStep}（${goalTitle}）` : nextStep)
          : goalTitle
        addItem(
          `goal-${String(alloc.goal_id ?? items.length)}`,
          text,
          mins ? trf('约 {0} 分钟', [mins]) : undefined,
        )
      }
    }
    return items
  }, [matchingRollingBrief, currentBudget, scope])

  useEffect(() => {
    if (!rollingBriefDismissKey || rollingCandidates.length === 0) return
    const next: Record<string, boolean> = {}
    for (const item of rollingCandidates) next[item.id] = true
    setSelectedCandidateIds(next)
  }, [rollingBriefDismissKey, rollingCandidates])

  const docTarget = useMemo(() => ({ scope, key: activeDocKey }), [scope, activeDocKey])
  const doc = usePlanDoc(docTarget, serverPlan, !loadingDoc && !docError)

  const { goalTasks: offlineTasks, updateGoalTask } = useOfflineGoalTasks()
  const [evalTask, setEvalTask] = useState<OfflineGoalTaskItem | null>(null)
  const refreshEvaluation = () => {
    void qc.invalidateQueries({ queryKey: ['agent', 'goal-context'] })
    void qc.invalidateQueries({ queryKey: ['learning', 'dashboard'] })
    void qc.invalidateQueries({ queryKey: ['goals'] })
  }

  const dayOfflineTasks = useMemo(
    () => offlineTasks.filter(task => task.planned_date === day),
    [offlineTasks, day],
  )
  const canonicalDay = useMemo(
    () => (scope === 'day' ? dayPlanContents(doc.content, dayOfflineTasks) : { tasks: [], notes: [], done: 0, total: 0, ratio: 0 }),
    [scope, doc.content, dayOfflineTasks],
  )
  const canonicalTasks = canonicalDay.tasks

  // Aggregate per-day rail metadata from overview days + canonical offline tasks + active day live edits.
  const dayMetaByDate = useMemo(() => {
    const map = new Map<string, DayCellMeta>()
    const tasksByDate = new Map<string, OfflineGoalTaskItem[]>()
    for (const task of offlineTasks) {
      if (!task.planned_date) continue
      const list = tasksByDate.get(task.planned_date) ?? []
      list.push(task)
      tasksByDate.set(task.planned_date, list)
    }

    const overviewDays = new Map((overviewQuery.data?.days ?? []).map(d => [d.date, d]))
    const dates = new Set<string>([...overviewDays.keys(), ...tasksByDate.keys()])
    if (scope === 'day') dates.add(day)

    for (const date of dates) {
      const isLive = scope === 'day' && date === day
      const row = overviewDays.get(date)
      const content = isLive ? doc.content : (row?.content ?? '')
      const linkedTasks = tasksByDate.get(date) ?? []
      const mdStats = isLive ? statsOf(content) : { total: row?.checklist_total ?? 0, done: row?.checklist_done ?? 0 }
      const preview = isLive ? previewOf(content) : (row?.preview ?? previewOf(content))

      // Prefer canonical goal task progress when present, otherwise Markdown checklist progress.
      let total = mdStats.total
      let done = mdStats.done
      if (linkedTasks.length > 0) {
        const canonical = dayPlanContents(content, linkedTasks)
        total = canonical.total + canonical.notes.length
        done = canonical.done + canonical.notes.filter(n => n.done).length
      }

      const hasPlan = Boolean(content.trim()) || linkedTasks.length > 0
      map.set(date, {
        hasPlan,
        total,
        done,
        preview,
        firstTaskTitle: linkedTasks[0]?.title,
      })
    }
    return map
  }, [overviewQuery.data?.days, offlineTasks, scope, day, doc.content])

  // Upstream Month / Week content for the North Star context strip.
  const upstreamMonthKey = scope === 'week' ? primaryMonthForWeek(activeWeekKey) : day.slice(0, 7)
  const upstreamMonthContent = useMemo(() => {
    if (!activeOverview) return ''
    if (activeOverview.month_plan.period_key === upstreamMonthKey) {
      return activeOverview.month_plan.content
    }
    return activeOverview.recent_months.find(m => m.period_key === upstreamMonthKey)?.content ?? ''
  }, [activeOverview, upstreamMonthKey])

  const upstreamWeekKey = scope === 'day' ? isoWeekKeyForDay(day) : activeWeekKey
  const upstreamWeekContent = useMemo(() => {
    if (scope !== 'day') return ''
    const fromActive = activeOverview?.weeks.find(w => w.period_key === upstreamWeekKey)
    const fromVisible = overviewQuery.data?.weeks.find(w => w.period_key === upstreamWeekKey)
    return fromActive?.content ?? fromVisible?.content ?? ''
  }, [scope, activeOverview, overviewQuery.data, upstreamWeekKey])

  // Coach nudge draft banner (day view deep-link compatibility).
  const coachNudge = params.get('coach_nudge')
  const coachAttempt = params.get('coach_attempt')
  const draft = useQuery({
    queryKey: ['coach', 'draft', coachNudge, coachAttempt],
    queryFn: () => getCoachNudgeDraft(coachNudge!),
    enabled: scope === 'day' && Boolean(coachNudge && coachAttempt),
    retry: false,
  })
  const [confirming, setConfirming] = useState(false)

  usePageChrome({ title: '学习计划', bare: true })

  const goDay = (nextDay: string) => {
    void doc.flush()
    const p = new URLSearchParams(params)
    p.delete('scope')
    p.delete('period')
    p.set('date', nextDay)
    p.delete('coach_attempt')
    p.delete('coach_nudge')
    setParams(p)
    setRailOpen(false)
  }

  const goWeek = (nextWeek: string) => {
    void doc.flush()
    const p = new URLSearchParams(params)
    p.set('scope', 'week')
    p.set('period', nextWeek)
    p.delete('coach_attempt')
    p.delete('coach_nudge')
    setParams(p)
    setRailOpen(false)
  }

  const goMonth = (nextMonth: string) => {
    void doc.flush()
    const p = new URLSearchParams(params)
    p.set('scope', 'month')
    p.set('period', nextMonth)
    p.delete('coach_attempt')
    p.delete('coach_nudge')
    setParams(p)
    setRailOpen(false)
  }

  const handleScopeChange = (nextScope: PlanScope) => {
    if (nextScope === scope) return
    if (nextScope === 'month') {
      goMonth(scope === 'day' ? day.slice(0, 7) : primaryMonthForWeek(activeWeekKey))
      return
    }
    if (nextScope === 'week') {
      if (scope === 'day') {
        goWeek(isoWeekKeyForDay(day))
      } else if (day.slice(0, 7) === activeMonthKey) {
        goWeek(isoWeekKeyForDay(day))
      } else if (todayMonth === activeMonthKey) {
        goWeek(todayWeek)
      } else {
        goWeek(isoWeekKeyForDay(`${activeMonthKey}-01`))
      }
      return
    }
    // Switching back to day view
    if (scope === 'week') {
      const bounds = isoWeekBounds(activeWeekKey)
      if (bounds && day >= bounds.start && day <= bounds.end) goDay(day)
      else if (bounds && today >= bounds.start && today <= bounds.end) goDay(today)
      else goDay(bounds ? bounds.start : today)
      return
    }
    if (day.slice(0, 7) === activeMonthKey) goDay(day)
    else if (todayMonth === activeMonthKey) goDay(today)
    else goDay(`${activeMonthKey}-01`)
  }

  const handleJumpToday = () => {
    setMonth(todayMonth)
    if (scope === 'month') goMonth(todayMonth)
    else if (scope === 'week') goWeek(todayWeek)
    else goDay(today)
  }

  const applyPlan = async (generated: string, info?: AiAttributionInfo): Promise<boolean> => {
    if (!doc.canApply()) return false
    const before = doc.current()
    const { content: next, added } = mergeGenerated(before, generated)
    if (added === 0) {
      if (mergeGenerated('', generated).added === 0) {
        toast.warning('没有生成可用的待办清单，请重试')
        return false
      }
      toast.info('没有新的事项', { description: '生成的要点都已经在这份计划里了。' })
      return true
    }
    // Let the editor's controlled value sync suppress WYSIWYG change events.
    doc.setContent(next, 'ai_apply')
    const saved = await doc.flush()
    if (!doc.isActive()) return false
    if (!saved) {
      toast.warning('尚未确认计划保存成功，请核对编辑器中的草稿并重试')
      return false
    }
    // Edits during the save have their own acknowledgement; never count or
    // undo them as part of this import.
    if (doc.current() !== next) return true
    if (info) setAttribution(info)
    const undo = () => {
      if (!doc.canApply() || doc.current() !== next) return
      doc.setContent(before)
      setAttribution(null)
    }
    toast.success(`计划正文已保存，新增 ${added} 项`, {
      description: '这些是计划清单项，没有新建目标任务。',
      actions: [{ label: '撤销', onClick: undo }],
    })
    return true
  }

  const dismissRollingBrief = () => {
    if (!rollingBriefDismissKey) return
    setDismissedBriefKeys(prev => {
      const next = { ...prev, [rollingBriefDismissKey]: true }
      const keys = Object.keys(next)
      const trimmed = keys.length > 30
        ? Object.fromEntries(keys.slice(-30).map(k => [k, true]))
        : next
      try {
        localStorage.setItem(handledBriefStorageKey, JSON.stringify(trimmed))
      } catch {
        /* ignore quota / restricted storage errors */
      }
      return trimmed
    })
  }

  const adoptRollingBrief = async () => {
    if (!matchingRollingBrief || !(await doc.flush()) || !doc.canApply()) return
    const chosen = rollingCandidates.filter(item => selectedCandidateIds[item.id] !== false)
    if (chosen.length === 0) return
    const payload = chosen.map(item => `- [ ] ${item.text}`).join('\n')
    const saved = await applyPlan(payload)
    if (saved) dismissRollingBrief()
  }

  const generate = async () => {
    setGenerating(true)
    setAttribution(null)
    try {
      if (!(await doc.flush()) || !doc.canApply()) return
      const requestedVersion = doc.version()
      const r = scope === 'day' ? await generateDailyPlan(day) : await generatePeriodPlan(scope, activeDocKey)
      if (!doc.isActive()) return
      const matches = 'date' in r
        ? scope === 'day' && r.date === day
        : r.period_type === scope && r.period_key === activeDocKey
      if (!matches) {
        toast.warning('生成结果与当前计划日期不符，请重试')
        return
      }
      if (r.base_version != null && r.base_version !== requestedVersion) {
        void qc.invalidateQueries({ queryKey: ['plans', 'overview'] })
        toast.warning('计划版本已变化，请核对后重新生成')
        return
      }
      await applyPlan(r.content || '', {
        scope,
        key: activeDocKey,
        generator: r.generator ?? 'llm',
        fallbackReason: r.fallback_reason,
        contextSources: r.context_sources,
      })
    } catch (error) {
      if (doc.isActive()) toast.error(getApiErrorMessage(error, '生成计划失败'))
    } finally {
      setGenerating(false)
    }
  }

  const toggleCanonicalTask = async (entry: (typeof canonicalTasks)[number]) => {
    if (entry.localId) {
      const task = offlineTasks.find(task => task._localId === entry.localId)
      if (!entry.done && task && requiresTaskEvaluation(task)) {
        setEvalTask(task)
        return
      }
      try {
        await updateGoalTask(entry.localId, {
          status: entry.done ? 'pending' : 'completed',
        })
        refreshEvaluation()
      } catch (error) {
        toast.error(getApiErrorMessage(error, '更新任务失败'))
      }
    } else if (entry.documentLine !== undefined) {
      void syncEngine.syncAll()
      toast.warning('任务还没有同步到本机', { description: '正在同步，请稍后再勾选。' })
    }
  }

  const confirmDraft = async () => {
    if (!coachNudge || !coachAttempt) return
    setConfirming(true)
    try {
      if (!(await doc.flush()) || !doc.canApply()) return
      const r = await confirmCoachNudgeDraft(coachNudge, coachAttempt)
      const created = r?.result?.created
      if (!r?.ok || !created || !Array.isArray(created.items)) throw new Error('草案确认失败，请刷新后重试')
      if (!created.items.length && created.skipped_items?.length) {
        toast.info('没有新的事项', { description: '生成的要点都已经在这份计划里了。' })
      } else if (created.plan?.id && created.items.length && created.items.every((item: { id?: number }) => item?.id)) {
        toast.success(r.result.message || '已加入计划')
      } else {
        throw new Error('暂时无法确认任务是否已加入计划，请刷新核对')
      }
      const planDate = String(created.plan?.date || draft.data?.draft.date || day)
      void qc.invalidateQueries({ queryKey: ['plans'] })
      void syncEngine.syncAll()
      void qc.invalidateQueries({ queryKey: ['agent', 'goal-context'] })
      if (doc.isActive()) goDay(isPlainDay(planDate) ? planDate : day)
    } catch (error) {
      toast.error(getApiErrorMessage(error, '确认失败'))
    } finally {
      setConfirming(false)
    }
  }

  // Editorial headings, breadcrumbs, placeholders & single AI button label.
  const docStats = useMemo(() => statsOf(doc.content), [doc.content])
  const hasDocContent = Boolean(doc.content.trim())

  const headerMeta = useMemo(() => {
    if (scope === 'month') {
      const bounds = monthBounds(activeMonthKey)
      return {
        kicker: tr('月计划'),
        kickerRange: formatDateRange(bounds.start, bounds.end),
        primary: formatMonth(activeMonthKey),
        secondary: formatDateRange(bounds.start, bounds.end),
        currentTag: activeMonthKey === todayMonth ? tr('本月') : null,
        aiLabel: hasDocContent ? tr('AI 补充本月计划') : tr('AI 拟定本月计划'),
        placeholder: tr('写下这个月最想推进的 2–3 条主线，输入 - [ ] 可创建可勾选里程碑，或点上方按钮让 AI 帮你拟定。'),
      }
    }
    if (scope === 'week') {
      const bounds = isoWeekBounds(activeWeekKey)
      const rangeText = bounds ? formatDateRange(bounds.start, bounds.end) : activeWeekKey
      const weekHeading = formatWeekHeading(activeWeekKey)
      return {
        kicker: trf('周计划 · {0}', [weekHeading]),
        kickerRange: rangeText,
        primary: weekHeading,
        secondary: rangeText,
        currentTag: activeWeekKey === todayWeek ? tr('本周') : null,
        aiLabel: hasDocContent ? tr('AI 补充本周计划') : tr('AI 排这一周'),
        placeholder: tr('拆解这一周的重点与节奏，输入 - [ ] 可直接生成勾选任务，或点上方按钮让 AI 排这一周。'),
      }
    }
    const title = dayTitle(day, today)
    return {
      kicker: tr('日计划'),
      kickerRange: `${formatMonth(day.slice(0, 7))} · ${formatWeekHeading(isoWeekKeyForDay(day))}`,
      primary: title.primary,
      secondary: title.secondary,
      currentTag: null,
      aiLabel: hasDocContent ? tr('AI 补充这一天') : tr('AI 排这一天'),
      placeholder: tr('写下今天的安排或学习复盘，输入 - [ ] 可直接生成勾选任务，或点上方按钮让 AI 排这一天。'),
    }
  }, [scope, activeMonthKey, activeWeekKey, day, today, todayMonth, todayWeek, hasDocContent])

  return (
    <div className={s.root} data-rail={railOpen ? 'open' : undefined}>
      <EvalDialog
        open={!!evalTask}
        task={evalTask}
        onOpenChange={open => {
          if (!open) setEvalTask(null)
        }}
        onEvaluated={refreshEvaluation}
        onSkip={async () => {
          if (!evalTask) return
          await updateGoalTask(evalTask._localId, { status: 'completed' })
          refreshEvaluation()
          toast.success('已完成。下次学完讲两句，就能看到自己掌握了多少。')
        }}
      />

      <PlanRail
        scope={scope}
        month={month}
        activeMonthKey={activeMonthKey}
        activeWeekKey={activeWeekKey}
        activeDay={day}
        today={today}
        overview={overviewQuery.data}
        dayMetaByDate={dayMetaByDate}
        loading={overviewQuery.isLoading}
        liveContent={doc.content}
        onScopeChange={handleScopeChange}
        onMonthChange={setMonth}
        onPickDay={goDay}
        onPickWeek={goWeek}
        onPickMonth={goMonth}
        onJumpToday={handleJumpToday}
      />

      <section className={s.doc} aria-label="计划编辑区">
        <div className={s.docBar} data-scrolled={scrolled || undefined}>
          <span className="mx-show-compact">
            <Button size="sm" variant="secondary" icon={<CalendarDays />} onClick={() => setRailOpen(true)}>
              日历
            </Button>
          </span>

          <div className={s.kicker}>
            <span className={s.kickerIcon} aria-hidden>
              {scope === 'month' ? <Layers /> : scope === 'week' ? <CalendarRange /> : <CalendarDays />}
            </span>
            <span className={s.kickerLabel}>{headerMeta.kicker}</span>
            <span className={s.kickerDot} aria-hidden>·</span>
            <span className={s.kickerRange}>{headerMeta.kickerRange}</span>
          </div>

          <span className={s.spacer} />
          <SaveIndicator state={doc.state} error={doc.error} onRetry={() => void doc.retry()} />
        </div>

        <div
          ref={scrollRef}
          className={s.docScroll}
          onScroll={e => {
            const next = e.currentTarget.scrollTop > 12
            if (next !== scrolled) setScrolled(next)
          }}
        >
          <div className={s.page}>
            {doc.state === 'conflict' && (
              <Notice tone="warning" title="服务器计划已更新，本机草稿仍保留" className={s.draft}>
                <p>请先核对两份内容。合并时采用服务器最新的任务关联，本机草稿会完整保留供你整理。</p>
                {doc.conflict ? (
                  <>
                    <Textarea aria-label="服务器最新计划" readOnly value={doc.conflict.content} rows={5} />
                    <Button
                      size="sm"
                      onClick={doc.keepBoth}
                    >
                      保留两份并继续编辑
                    </Button>
                  </>
                ) : (
                  <Button size="sm" onClick={() => void doc.retry()}>
                    重新读取服务器计划
                  </Button>
                )}
                {doc.error && <p role="alert">{doc.error}</p>}
              </Notice>
            )}

            {doc.restored && doc.state !== 'conflict' && (
              <Notice tone="ink" className={s.draft}>
                已恢复本机未保存的草稿，请核对后保存。
              </Notice>
            )}

            {scope === 'day' && (draft.data || draft.isLoading) && (
              <Notice
                tone="ink"
                className={s.draft}
                title={draft.data?.nudge.title || '教练准备了一份计划草案'}
                actions={
                  draft.data && (
                    <Button size="sm" variant="primary" loading={confirming} onClick={() => void confirmDraft()}>
                      确认加入
                    </Button>
                  )
                }
              >
                {draft.data
                  ? `将加入：${(draft.data.draft.items ?? []).map(i => i.title).filter(Boolean).join('；') || '一个最小学习计划'}。确认之前不会写入。`
                  : '正在读取草案…'}
              </Notice>
            )}

            <header className={s.docHeader} key={activeTargetId}>
              <div className={s.titleGroup}>
                <div className={s.titleRow}>
                  <h1 className={s.datePrimary}>{headerMeta.primary}</h1>
                  {headerMeta.currentTag && <span className={s.headTag}>{headerMeta.currentTag}</span>}
                  {docStats.total > 0 && (
                    <span
                      className={s.progressPill}
                      data-done={docStats.done === docStats.total || undefined}
                      aria-label={`清单已完成 ${docStats.done} 项，共 ${docStats.total} 项`}
                    >
                      <ProgressRing
                        value={docStats.ratio}
                        size={14}
                        stroke={2}
                        color={docStats.done === docStats.total ? 'var(--mx-success)' : 'var(--mx-ink)'}
                      />
                      <span>{trf('已完成 {0}/{1}', [docStats.done, docStats.total])}</span>
                    </span>
                  )}
                </div>
                <span className={s.dateSecondary}>{headerMeta.secondary}</span>
              </div>

              {!(!loadingDoc && !docError && showRollingBrief && matchingRollingBrief && rollingCandidates.length > 0) && (
                <div className={s.actionCluster}>
                  <Button
                    className={`${s.aiBtn} ${hasDocContent ? s.aiSurfaceBtn : ''}`.trim()}
                    data-generating={generating || undefined}
                    variant={hasDocContent ? 'secondary' : 'primary'}
                    icon={<Sparkles />}
                    loading={generating}
                    disabled={loadingDoc || docError || doc.state === 'conflict'}
                    onClick={() => void generate()}
                  >
                    {headerMeta.aiLabel}
                  </Button>
                </div>
              )}
            </header>

            {attribution && (
              <AiAttributionBanner info={attribution} onDismiss={() => setAttribution(null)} />
            )}

            {!loadingDoc && !docError && (
              <NorthStarStrip
                scope={scope}
                monthKey={upstreamMonthKey}
                monthContent={upstreamMonthContent}
                weekKey={upstreamWeekKey}
                weekContent={upstreamWeekContent}
                onOpenMonth={goMonth}
                onOpenWeek={goWeek}
              />
            )}

            {!loadingDoc && !docError && showRollingBrief && matchingRollingBrief && rollingCandidates.length > 0 && (() => {
              const selectedCount = rollingCandidates.filter(c => selectedCandidateIds[c.id] !== false).length
              const sharedFree = currentBudget && typeof currentBudget.shared_free_minutes === 'number'
                ? currentBudget.shared_free_minutes
                : null
              return (
                <section
                  className={s.rollingCard}
                  data-rolling-brief="active"
                  aria-label={scope === 'day' ? tr('今日学习建议') : tr('本周期学习建议')}
                >
                  <div className={s.rollingHead}>
                    <div className={s.rollingTitleWrap}>
                      <Sparkles className={s.rollingIcon} aria-hidden />
                      <h2 className={s.rollingTitle}>
                        {scope === 'day' ? tr('今日学习建议') : tr('本周期学习建议')}
                      </h2>
                      {sharedFree != null && (
                        <span className={s.rollingBudgetHint}>
                          {trf('今日剩余可用约 {0} 分钟', [sharedFree])}
                        </span>
                      )}
                    </div>
                    <div className={s.rollingActions}>
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={dismissRollingBrief}
                      >
                        {tr('暂不采纳')}
                      </Button>
                      <Button
                        size="sm"
                        variant="primary"
                        disabled={doc.state === 'conflict' || selectedCount === 0}
                        onClick={() => void adoptRollingBrief()}
                      >
                        {selectedCount < rollingCandidates.length
                          ? trf('采纳所选（{0}）到正文', [selectedCount])
                          : tr('采纳到正文')}
                      </Button>
                    </div>
                  </div>
                  <ul className={s.rollingList}>
                    {rollingCandidates.map(item => {
                      const checked = selectedCandidateIds[item.id] !== false
                      return (
                        <li key={item.id} className={s.rollingItem} data-checked={checked || undefined}>
                          <Checkbox
                            checked={checked}
                            onCheckedChange={v => {
                              setSelectedCandidateIds(prev => ({ ...prev, [item.id]: Boolean(v) }))
                            }}
                            label={(
                              <span className={s.rollingItemText}>
                                <span>{item.text}</span>
                                {item.meta && <small className={s.rollingItemMeta}>{item.meta}</small>}
                              </span>
                            )}
                          />
                        </li>
                      )
                    })}
                  </ul>
                </section>
              )
            })()}

            {docError ? (
              <Notice
                tone="danger"
                title="计划没能加载"
                actions={
                  <Button size="sm" onClick={() => void activeQuery.refetch()}>
                    重试
                  </Button>
                }
              >
                本机草稿仍保留，加载成功后可继续编辑。
              </Notice>
            ) : loadingDoc ? (
              <div className={s.skel} aria-busy="true" aria-label="正在加载计划">
                <Skeleton height={22} width="38%" radius={8} />
                <Skeleton height={16} width="78%" radius={6} />
                <Skeleton height={16} width="62%" radius={6} />
                <Skeleton height={16} width="48%" radius={6} />
              </div>
            ) : (
              <>
                {scope === 'day' && canonicalTasks.length > 0 && (
                  <section className={s.goalTasks} aria-labelledby="goal-tasks-title">
                    <div className={s.checkHead}>
                      <h2 id="goal-tasks-title" className={s.checkTitle}>
                        来自目标的任务
                      </h2>
                      <span className={s.checkCount}>
                        {canonicalDay.done} / {canonicalDay.total}
                      </span>
                      <ProgressBar
                        className={s.checkBar}
                        value={canonicalDay.ratio}
                        label="目标任务完成度"
                        color="var(--mx-success)"
                      />
                    </div>
                    <ul className={s.tasks}>
                      {canonicalTasks.map(t => (
                        <li key={t.key}>
                          <button
                            type="button"
                            className={s.task}
                            aria-pressed={t.done}
                            onClick={() => void toggleCanonicalTask(t)}
                          >
                            <span className={s.box} aria-hidden>
                              <Check />
                            </span>
                            <span className={s.taskText}>{t.title}</span>
                          </button>
                        </li>
                      ))}
                    </ul>
                  </section>
                )}

                <div className={`${s.editorCanvas} mx-md`}>
                  <Suspense fallback={<Skeleton height={260} radius={10} />}>
                    <MarkdownLiveEditor
                      key={activeTargetId}
                      value={doc.content}
                      onChange={next => doc.setContent(next)}
                      height="auto"
                      placeholder={headerMeta.placeholder}
                    />
                  </Suspense>
                </div>
              </>
            )}
          </div>
        </div>
      </section>
    </div>
  )
}

function SaveIndicator({
  state,
  error,
  onRetry,
}: {
  state: string
  error: string | null
  onRetry: () => void
}) {
  const text =
    state === 'saving'
      ? '正在保存…'
      : state === 'dirty'
        ? '有改动'
        : state === 'conflict'
          ? '等待处理冲突'
          : state === 'error'
            ? error || '保存失败'
            : '已保存'
  return (
    <span className={s.save} data-state={state} role="status">
      <i aria-hidden />
      <span>{text}</span>
      {state === 'error' && (
        <Button size="sm" variant="ghost" onClick={onRetry}>
          重试
        </Button>
      )}
    </span>
  )
}
