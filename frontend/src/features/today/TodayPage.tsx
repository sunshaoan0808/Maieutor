import { MotivationQuoteContent } from '../../ui/MotivationQuoteContent'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArrowRight,
  BookOpenCheck,
  Check,
  CircleX,
  Compass,
  Pencil,
  Play,
  RefreshCw,
  Shuffle,
  Target,
  Timer,
  X,
} from 'lucide-react'
import {
  Button,
  Cite,
  Empty,
  IconButton,
  LinkButton,
  Notice,
  ProgressRing,
  Section,
  Skeleton,
  toast,
  useSoftReveal,
} from '../../ui'
import { useAuthStore } from '../../stores/authStore'
import { dayDiff, formatFullDay, localDay } from '../../lib/dates'
import { usePomodoroStore } from '../../stores/pomodoroStore'
import { getLearningFocus, listCoachNudges, recordFrictionAction, type LearningFocusView } from '../../services/coachApi'
import { executeAgentAction, recordAgentActionFeedback } from '../../services/agentApi'
import { updateGoalTask } from '../../services/goalApi'
import { usePageChrome, useShell } from '../../app/shell/shellStore'
import { qk, invalidateToday } from '../../app/queryClient'
import type { OfflineGoalTaskItem } from '../../hooks/useOfflineGoalTasks'
import { EvalDialog } from '../learning/EvalDialog'
import { asEvaluationTask, requiresTaskEvaluation } from '../learning/taskEvaluation'
import { useCompanion } from '../companion/companionStore'
import { EvidencePanel } from './EvidencePanel'
import { TodayDataNotices } from './TodayDataNotices'
import { CoachSuggestion, todayCoachSuggestion } from './CoachSuggestion'
import { LearningHandoff } from './LearningHandoff'
import { JournalStrip } from './JournalStrip'
import { DayProgressCard, ProgressTags, useDayProgress } from './DayProgressCard'
import { tr, trf } from '../../i18n'
import {
  shouldOfferFocusTimer,
  useTodayData,
  type Candidate,
  type DraftCard,
  type QueueItem,
  type TodayTaskLimitSetting,
} from './useTodayData'
import s from './today.module.css'

const QUEUE_ICON: Record<QueueItem['kind'], JSX.Element> = {
  focus: <Timer />,
  task: <Target />,
  wrong: <CircleX />,
  review: <BookOpenCheck />,
}
const QUEUE_LABEL: Record<QueueItem['kind'], string> = { focus: '专注', task: '任务', wrong: '错题', review: '复习' }

function greeting(h: number) {
  if (h < 5) return '夜深了'
  if (h < 11) return '早上好'
  if (h < 14) return '中午好'
  if (h < 18) return '下午好'
  return '晚上好'
}

function daysUntil(deadline?: string | null): number | null {
  if (!deadline) return null
  return dayDiff(deadline)
}

/* ============================================================================
   Page
   ========================================================================== */
export function TodayPage() {
  const userId = useAuthStore(st => st.user?.id)
  const data = useTodayData()
  const [activeCite, setActiveCite] = useState<number | null>(null)
  const focus = useQuery({
    queryKey: ['coach', 'focus', userId],
    queryFn: () => getLearningFocus(),
    enabled: userId != null,
    staleTime: 20_000,
    refetchOnWindowFocus: true,
  })
  const nudges = useQuery({
    queryKey: ['today', 'coach-suggestion', userId],
    queryFn: () => listCoachNudges(undefined, 30),
    enabled: userId != null,
    staleTime: 20_000,
    refetchOnWindowFocus: true,
  })
  const hasCoachSuggestion = Boolean(todayCoachSuggestion(nudges.data ?? null))
  const refreshAll = () => {
    data.refetchAll()
    void focus.refetch()
    void nudges.refetch()
  }
  const [pick, setPick] = useState(0)
  const setAsideOpen = useShell(st => st.setAsideOpen)
  const candidates = data.plan.candidates
  const current = candidates.length ? candidates[pick % candidates.length] : null
  const primaryTitle =
    focus.data && (focus.data.primary_focus.priority_tier === 'P1' || focus.data.primary_focus.priority_tier === 'P2')
      ? focus.data.primary_focus.title
      : current?.title

  const openCite = (n: number) => {
    setActiveCite(n)
    setAsideOpen(true)
  }

  const aside = useMemo(
    () => (
      <EvidencePanel
        sources={data.sources}
        active={activeCite}
        onActive={setActiveCite}
        memories={data.memories}
        candidates={data.candidates.data ?? []}
      />
    ),
    [data.sources, activeCite, data.memories, data.candidates.data],
  )

  usePageChrome({
    title: '今天',
    aside,
    asideLabel: '依据',
    actions: (
      <IconButton label="刷新今天的建议" onClick={refreshAll}>
        <RefreshCw />
      </IconButton>
    ),
  })

  // The evidence rail stays closed until the learner asks "why" (a citation opens it).
  const pageRef = useRef<HTMLDivElement | null>(null)
  useSoftReveal(pageRef, [data.loading])
  const setCompanionContext = useCompanion(st => st.setContext)
  useEffect(() => {
    setCompanionContext(primaryTitle ?? null)
    return () => setCompanionContext(null)
  }, [primaryTitle, setCompanionContext])

  if (data.error) {
    return (
      <div className={s.page}>
        <Greeting data={data} />
        <Notice
          tone="danger"
          title="今天的学习安排暂时没能加载"
          actions={
            <Button size="sm" variant="secondary" icon={<RefreshCw />} onClick={data.refetchAll}>
              重新加载
            </Button>
          }
        >
          本地学习服务没有返回数据。确认后端已启动后再试一次。
        </Notice>
      </div>
    )
  }

  return (
    <div ref={pageRef} className={s.page}>
      <Greeting data={data} />
      <TodayDataNotices data={data} />
      <div data-reveal>
        <OneThing
          data={data}
          focus={focus.data ?? null}
          current={current}
          pick={pick}
          onPick={() => setPick(p => p + 1)}
          activeCite={activeCite}
          onCite={openCite}
        />
      </div>
      <div className={s.below} data-reveal>
        <DayProgressCard nextTitle={primaryTitle} />
        <JournalStrip />
        <Queue data={data} />
        <div id="drafts" className={s.proposals}>
          <CoachSuggestion />
          {hasCoachSuggestion ? (
            data.draftCards.length > 0 && (
              <details className={s.moreDrafts}>
                <summary className={s.moreDraftsSummary}>
                  {trf('还有 {0} 条待确认学习草案', [data.draftCards.length])}
                </summary>
                <div className={s.moreDraftsBody}>
                  <Drafts data={data} onCite={openCite} compact />
                </div>
              </details>
            )
          ) : (
            <Drafts data={data} onCite={openCite} />
          )}
        </div>
        <div className={s.handoffBar}>
          <span className={s.handoffHint}>{tr('学习交接 · 记录今日断点，下次直接续学')}</span>
          <LearningHandoff />
        </div>
        <DailyQuote data={data} />
      </div>
    </div>
  )
}

type Data = ReturnType<typeof useTodayData>

/* ============================================================================
   Greeting
   ========================================================================== */
function Greeting({ data }: { data: Data }) {
  const navigate = useNavigate()
  const user = useAuthStore(st => st.user)
  const dayProgress = useDayProgress()
  const hasTodayProgress = Boolean(dayProgress.isSuccess && !dayProgress.isError && dayProgress.data?.has_activity)
  const now = new Date()
  const goal = data.ctx.data?.active_goal
  const progress = goal?.progress
  const left = daysUntil(goal?.deadline)
  const doneToday = data.queue.filter(q => q.done).length
  const ratio = data.queue.length > 0 ? doneToday / data.queue.length : 0

  return (
    <header className={s.greet}>
      <div>
        <div className={s.date}>
          <span>
            {formatFullDay(localDay(now))}
          </span>
          {left !== null && left >= 0 && (
            <>
              <i />
              <span>
                距目标截止 <span className="mx-num">{left}</span> 天
              </span>
            </>
          )}
        </div>
        <h1 className={s.hello}>
          {greeting(now.getHours())}，{user?.username ?? '同学'}
        </h1>
        {data.loading ? (
          <Skeleton width={220} height={14} style={{ marginTop: 10 }} />
        ) : (
          <GreetingSummary data={data} hasTodayProgress={hasTodayProgress} />
        )}
      </div>
      {goal ? (
        <div className={s.goalPill}>
          <button type="button" className={s.goalMain} onClick={() => navigate('/goals')}>
            <ProgressRing value={ratio} size={36} stroke={3} label={`今日安排完成 ${Math.round(ratio * 100)}%`}>
              <span className={s.goalPct}>{Math.round(ratio * 100)}%</span>
            </ProgressRing>
            <span className={s.goalText}>
              <span className={s.goalTitle}>{goal.title}</span>
              <span className={s.goalMeta}>
                待办 {progress?.pending_task_count ?? 0}
                {progress?.overdue_task_count ? ` · 逾期 ${progress.overdue_task_count}` : ''}
              </span>
            </span>
          </button>
          <button
            type="button"
            className={s.goalRouteBtn}
            aria-label={tr('查看学习路线')}
            onClick={() => navigate('/roadmap')}
          >
            <span>{tr('查看路线')}</span>
            <ArrowRight aria-hidden />
          </button>
        </div>
      ) : (
        <button type="button" className={s.roadmapPill} onClick={() => navigate('/roadmap')}>
          <Compass aria-hidden />
          <span>{tr('查看学习路线')}</span>
          <ArrowRight aria-hidden />
        </button>
      )}
    </header>
  )
}

/* ============================================================================
   One thing to do now — picked from what applies, never a list of steps
   ========================================================================== */
function GreetingSummary({ data, hasTodayProgress }: { data: Data; hasTodayProgress: boolean }) {
  if (data.criticalStates.tasks !== 'ready' || data.criticalStates.reviews !== 'ready') {
    return <p className={s.helloSub}>{tr('部分安排尚未更新。')}</p>
  }

  const parts: string[] = []
  if (!hasTodayProgress) {
    const total = data.queue.length
    const done = data.queue.filter(q => q.done).length
    if (data.plan.minimumDone) parts.push(tr('今天的最小一步已经完成'))
    else if (total === 0) parts.push(tr('今天还没有安排'))
    else if (done === total) parts.push(tr('今天的安排都完成了'))
    else parts.push(trf('今天完成 {0} / {1} 件', [done, total]))
  }

  const d = data.dashboard.data
  if (d && d.due_review_count > 0) {
    parts.push(trf('待复习 {0} 项', [d.due_review_count]))
  }
  const days = data.week.data ?? []
  if (days.length > 0) {
    const activeDays = days.filter(x => (x.total_minutes ?? 0) > 0).length
    parts.push(trf('本周学习 {0} / 7 天', [activeDays]))
  }

  if (parts.length === 0) return null
  return <p className={s.helloSub}>{parts.join(' · ')}</p>
}

function FrictionEscape({
  focus,
  userId,
}: {
  focus: LearningFocusView | null
  userId: number | undefined
}) {
  const navigate = useNavigate()
  const qc = useQueryClient()
  const friction = focus?.friction
  const commitmentId = friction?.commitment_id || focus?.primary_focus.commitment_id || ''
  const optOutKey = `mx_friction_optout:${userId ?? 0}:${commitmentId || 'current'}`
  const [optedOut, setOptedOut] = useState(() => {
    try {
      return localStorage.getItem(optOutKey) === '1'
    } catch {
      return false
    }
  })

  if (
    !friction
    || (friction.state !== 'suspected' && friction.state !== 'confirmed')
    || !friction.allow_one_minute_escape
    || friction.opted_out
    || optedOut
  ) {
    return null
  }

  const goalId = focus?.primary_focus.goal_id ?? focus?.goal_summary?.id ?? null

  const openProbe = (question: string, badge: string, mode: '1min' | 'alt') => {
    if (commitmentId) {
      void recordFrictionAction({
        commitment_id: commitmentId,
        action: 'escape_used',
        goal_id: goalId,
        mode,
      }).then(res => {
        if (res?.ok) void qc.invalidateQueries({ queryKey: ['coach', 'focus'] })
      })
    }
    const qs = new URLSearchParams({
      probe: question,
      probe_hook_id: `friction:${mode}:${commitmentId || 'current'}`,
      probe_title: focus.primary_focus.title,
      probe_badge: badge,
      probe_role: 'check',
      probe_commitment_id: commitmentId || 'current',
    })
    if (focus.primary_focus.evidence_label) qs.set('probe_evidence', focus.primary_focus.evidence_label)
    navigate(`/?${qs.toString()}`)
  }

  const dismissForever = () => {
    try {
      localStorage.setItem(optOutKey, '1')
    } catch { /* ignore storage restrictions */ }
    setOptedOut(true)
    if (commitmentId) {
      void recordFrictionAction({
        commitment_id: commitmentId,
        action: 'opt_out',
        goal_id: goalId,
      }).then(res => {
        if (res?.ok) void qc.invalidateQueries({ queryKey: ['coach', 'focus'] })
      })
    }
  }

  return (
    <details className={s.frictionBox}>
      <summary className={s.frictionSummary}>{tr('卡住了？先缩到 1 分钟起步')}</summary>
      <div className={s.frictionBody}>
        {friction.reason && <p className={s.frictionNote}>{friction.reason}</p>}
        <div className={s.frictionActions}>
          {friction.one_minute_prompt && (
            <Button
              size="sm"
              variant="secondary"
              onClick={() => openProbe(friction.one_minute_prompt!, '1 分钟破冰', '1min')}
            >
              {tr('缩到 1 分钟')}
            </Button>
          )}
          {friction.alternate_prompt && (
            <Button
              size="sm"
              variant="ghost"
              onClick={() => openProbe(friction.alternate_prompt!, '换种练法', 'alt')}
            >
              {tr('换种方式理解')}
            </Button>
          )}
          <button type="button" className={s.frictionOptOut} onClick={dismissForever}>
            {tr('不再建议换方法')}
          </button>
        </div>
      </div>
    </details>
  )
}

function OneThing({ data, focus, current, pick, onPick, activeCite, onCite }: {
  data: Data
  focus: LearningFocusView | null
  current: Candidate | null
  pick: number
  onPick: () => void
  activeCite: number | null
  onCite: (n: number) => void
}) {
  const navigate = useNavigate()
  const userId = useAuthStore(st => st.user?.id)
  const focusMinutes = usePomodoroStore(st => st.focusDuration)
  const { candidates, extras, minimumDone, setup } = data.plan
  const progress = useDayProgress()
  const focusLabel = `专注 ${focusMinutes} 分钟`

  if (data.loading) {
    return (
      <section className={s.next} aria-busy="true" aria-label="今天这一件事">
        <Skeleton width={90} height={12} />
        <Skeleton width="62%" height={24} style={{ margin: '14px 0 20px' }} />
        <div className={s.skelStack}>
          <Skeleton height={16} />
          <Skeleton height={16} width="74%" />
        </div>
      </section>
    )
  }

  const authoritative =
    focus?.primary_focus && (focus.primary_focus.priority_tier === 'P1' || focus.primary_focus.priority_tier === 'P2')
      ? focus.primary_focus
      : null

  if (authoritative) {
    const tierTag = authoritative.priority_tier === 'P1' ? tr('能力验收') : tr('上次断点')
    return (
      <section className={s.next} aria-labelledby="next-title">
        <div className={s.nextHead}>
          <Compass aria-hidden />
          {tr('今天这一件事')}
          <span className={s.nextHeadMuted}>{tierTag}</span>
        </div>
        <h2 id="next-title" className={s.nextTitle}>
          {authoritative.title}
        </h2>
        {(authoritative.reason || authoritative.handoff_summary?.next_step) && (
          <div className={s.rationale}>
            {authoritative.reason && (
              <div className={s.reason}>
                <span className={s.reasonLabel}>{tr('为什么')}</span>
                <span>{authoritative.reason}</span>
              </div>
            )}
            {authoritative.handoff_summary?.next_step && (
              <p className={s.recall}>
                <strong>{tr('下次从这里继续')}</strong>
                {authoritative.handoff_summary.next_step}
              </p>
            )}
          </div>
        )}
        <div className={s.nextActions}>
          <Button variant="primary" icon={<Play />} onClick={() => navigate(authoritative.route)}>
            {tr(authoritative.label || '继续')}
          </Button>
          {authoritative.evidence_label && (
            <span className={s.focusEvidence}>{authoritative.evidence_label}</span>
          )}
        </div>
        <FrictionEscape focus={focus} userId={userId} />
      </section>
    )
  }

  if (!data.recommendationsReady) {
    return <Notice title="今天的建议暂时不可用">请先重试上方未更新的数据。</Notice>
  }

  const todayProgress = progress.isSuccess && !progress.isError ? progress.data : undefined
  if (setup && !todayProgress?.has_activity) {
    return (
      <section className={s.next} aria-labelledby="next-title">
        <div className={s.nextHead}>
          <Compass aria-hidden />
          今天这一件事
        </div>
        <h2 id="next-title" className={s.nextTitle}>
          {setup.title}
        </h2>
        <p className={s.helloSub} style={{ marginTop: -8, marginBottom: 18 }}>
          {setup.reason}
        </p>
        <div className={s.nextActions}>
          <Button variant="primary" onClick={() => navigate('/materials?upload=1')}>
            导入资料
          </Button>
          <Button variant="secondary" onClick={() => useShell.getState().setOnboardingOpen(true)}>
            用示例数据体验
          </Button>
        </div>
      </section>
    )
  }

  if (todayProgress && todayProgress.tasks_total > 0 && todayProgress.tasks_done === todayProgress.tasks_total && todayProgress.due_reviews > 0) {
    return <section className={s.next} aria-labelledby="next-title" data-done>
      <h2 id="next-title" className={s.nextTitle} data-feedback="result">{trf('任务都完成了，还有 {0} 项复习', [todayProgress.due_reviews])}</h2>
      <div data-feedback="change"><ProgressTags progress={todayProgress} /></div>
      <div data-feedback="next"><Button variant="primary" onClick={() => navigate('/review')}>开始复习</Button></div>
    </section>
  }
  if (minimumDone && !todayProgress) {
    return <Notice title="学习进展暂时没能更新" actions={<Button size="sm" onClick={() => void progress.refetch()}>重试</Button>} />
  }
  if (todayProgress?.has_activity && todayProgress.tasks_done === todayProgress.tasks_total && todayProgress.due_reviews === 0) {
    return (
      <section className={s.next} aria-labelledby="next-title" data-done>
        <div className={s.nextHead}>
          <Check aria-hidden />
          今天
        </div>
        <h2 id="next-title" className={s.nextTitle} data-feedback="result">
          今天全部完成
        </h2>
        <div data-feedback="change"><ProgressTags progress={todayProgress} />
        <p>{trf('明天要复习 {0} 项', [todayProgress.tomorrow_reviews])}</p></div>
        <p className={s.helloSub} style={{ marginTop: -8, marginBottom: 18 }}>
          做到这里就够了。想多做一点的话，可以挑一件：
        </p>
        <div className={s.nextActions} data-feedback="next">
          {extras.map(c => (
            <Button key={c.key} size="sm" variant="secondary" onClick={() => navigate(c.route)}>
              {c.title}
            </Button>
          ))}
          <Button size="sm" variant="ghost" icon={<Timer />} onClick={() => navigate('/pomodoro')}>
            {`再专注 ${focusMinutes} 分钟`}
          </Button>
        </div>
      </section>
    )
  }

  if (!current) {
    return (
      <section className={s.next} aria-labelledby="next-title">
        <div className={s.nextHead}>
          <Compass aria-hidden />
          今天这一件事
        </div>
        <h2 id="next-title" className={s.nextTitle}>
          从一件小事开始
        </h2>
        <p className={s.helloSub} style={{ marginTop: -8, marginBottom: 18 }}>
          现在没有到期复习，也没有今天的计划。专注一段时间读读资料，或者先安排今天要做的事。
        </p>
        <div className={s.nextActions}>
          <Button variant="secondary" onClick={() => navigate(`/plans?date=${data.today}`)}>
            安排今天
          </Button>
        </div>
      </section>
    )
  }

  const index = pick % candidates.length
  return (
    <section className={s.next} aria-labelledby="next-title">
      <div className={s.nextHead}>
        <Compass aria-hidden />
        今天这一件事
        {candidates.length > 1 && (
          <span className={s.nextHeadMuted}>
            <span className="mx-num">{index + 1}</span> / <span className="mx-num">{candidates.length}</span>
          </span>
        )}
      </div>
      <h2 id="next-title" className={s.nextTitle}>
        {current.title}
      </h2>

      {(current.reason || current.recall) && (
        <div className={s.rationale}>
          {current.reason && (
            <div className={s.reason}>
              <span className={s.reasonLabel}>为什么</span>
              <span>
                {current.reason}{' '}
                {current.cites.map(c => (
                  <Cite key={c} n={c} active={activeCite === c} onClick={() => onCite(c)} />
                ))}
              </span>
            </div>
          )}
          {current.recall && (
            <p className={s.recall}>
              <strong>开始前先想一想</strong>
              {current.recall}
            </p>
          )}
        </div>
      )}

      <div className={s.nextActions}>
        <Button variant="primary" icon={<Play />} onClick={() => navigate(current.route)}>
          {current.cta}
        </Button>
        {shouldOfferFocusTimer(current) && (
          <Button variant="secondary" icon={<Timer />} onClick={() => navigate('/pomodoro')}>
            {focusLabel}
          </Button>
        )}
        <span className={s.spacer} />
        {candidates.length > 1 && (
          <Button variant="ghost" size="sm" icon={<Shuffle />} onClick={onPick}>
            换一件
          </Button>
        )}
        <Button variant="ghost" size="sm" icon={<Pencil />} onClick={() => navigate('/plans')}>
          调整计划
        </Button>
      </div>
      <FrictionEscape focus={focus} userId={userId} />
    </section>
  )
}

/* ============================================================================
   Queue — today's timeline
   ========================================================================== */
function Queue({ data }: { data: Data }) {
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [pending, setPending] = useState<Record<string, boolean>>({})
  const [evalTask, setEvalTask] = useState<OfflineGoalTaskItem | null>(null)
  const items = data.queue
  const nowKey = items.find(q => !q.done)?.key
  const left = items.filter(q => !q.done).length

  const complete = async (item: QueueItem, skipEvaluation = false) => {
    if (!item.taskId) return
    const task = data.tasks.data?.find(task => task.id === item.taskId)
    if (!task) { toast.warning('任务信息尚未更新，请刷新后重试'); return }
    if (!skipEvaluation && requiresTaskEvaluation(task)) {
      setEvalTask(asEvaluationTask(task))
      return
    }
    setPending(p => ({ ...p, [item.key]: true }))
    try {
      const completed = await updateGoalTask(item.taskId, { status: 'completed' })
      const progress = completed?.day_progress
      toast.success(skipEvaluation ? '已完成。下次学完讲两句，就能看到自己掌握了多少。'
        : task.is_carryover ? '已完成补学任务，接下来继续未完成的路线内容'
        : progress ? trf('完成一项 · 今天 {0} / {1}', [progress.done, progress.total]) : '完成一项', {
        description: item.title,
        actions: [
          {
            label: '撤销',
            onClick: () => {
              void updateGoalTask(item.taskId!, { status: 'pending' }).then(() => {
                void qc.invalidateQueries({ queryKey: qk.dailyTasks(data.today) })
                void qc.invalidateQueries({ queryKey: qk.dashboard })
              })
            },
          },
        ],
      })
      await Promise.all([
        qc.invalidateQueries({ queryKey: qk.dailyTasks(data.today) }),
        qc.invalidateQueries({ queryKey: qk.dashboard }),
        qc.invalidateQueries({ queryKey: qk.goalContext() }),
      ])
    } catch (error) {
      toast.error(error instanceof Error ? error.message : '更新任务失败')
    } finally {
      setPending(p => ({ ...p, [item.key]: false }))
    }
  }

  return (
    <>
    <EvalDialog open={!!evalTask} task={evalTask} onOpenChange={open => { if (!open) setEvalTask(null) }}
      onEvaluated={() => { invalidateToday(qc) }}
      onSkip={async () => {
        const item = items.find(item => item.taskId === evalTask?._serverId)
        if (item) await complete(item, true)
      }} />
    <Section
      title="今日安排"
      meta={items.length > 0 ? `${items.length - left} / ${items.length} 已完成` : undefined}
      aside={
        <span className={s.queueAside}>
          <select
            className={s.queueLimitSelect}
            aria-label="今日路线任务上限"
            value={data.dailyLimit}
            onChange={e => data.setDailyLimit(e.target.value as TodayTaskLimitSetting)}
          >
            <option value="auto">默认 3–5 条</option>
            <option value="3">最多 3 条</option>
            <option value="4">最多 4 条</option>
            <option value="5">最多 5 条</option>
            <option value="all">显示全部</option>
          </select>
          <LinkButton onClick={() => navigate(`/plans?date=${data.today}`)}>查看计划</LinkButton>
        </span>
      }
    >
      {data.tasks.isLoading || data.reviews.isLoading ? (
        <div className={s.skelStack}>
          {[0, 1, 2].map(i => (
            <Skeleton key={i} height={46} radius={10} />
          ))}
        </div>
      ) : items.length === 0 && !data.queueKnownEmpty ? (
        <Notice title="今日安排暂时不可用">请先重试上方未更新的数据。</Notice>
      ) : items.length === 0 ? (
        <Empty
          align="start"
          icon={<Target />}
          title="今天还没有安排"
          body="从目标里挑一个任务，或者让教练根据资料生成今天的计划。"
          actions={
            <>
              <Button size="sm" variant="secondary" onClick={() => navigate(`/plans?date=${data.today}`)}>
                安排今天的学习
              </Button>
              <Button size="sm" variant="ghost" onClick={() => navigate('/goals')}>
                打开目标
              </Button>
            </>
          }
        />
      ) : (
        <ul className={s.queue}>
          {items.map(q => {
            const isNow = q.key === nowKey
            return (
              <li key={q.key} className={s.qItem} data-done={q.done || undefined} data-now={isNow || undefined}>
                <span className={s.qTime} aria-hidden>
                  {q.done ? tr('完成') : isNow ? tr('现在') : ''}
                </span>
                {q.taskId && !q.done ? (
                  <button
                    type="button"
                    className={s.qDot}
                    data-now={isNow || undefined}
                    aria-label={`标记完成：${q.title}`}
                    disabled={pending[q.key]}
                    onClick={() => void complete(q)}
                  >
                    {isNow ? QUEUE_ICON[q.kind] : <Check />}
                  </button>
                ) : (
                  <span className={s.qDot} aria-hidden>
                    {q.done ? <Check /> : QUEUE_ICON[q.kind]}
                  </span>
                )}
                <span className={s.qBody}>
                  <span className={s.qTitle}>{q.title}</span>
                  <span className={s.qDetail}>
                    <span className={s.qKind} data-tone={q.tone}>
                      {QUEUE_LABEL[q.kind]}
                    </span>
                    {q.detail && (
                      <>
                        ·<span className="mx-truncate">{q.detail}</span>
                      </>
                    )}
                  </span>
                </span>
                <span className={s.qGo}>
                  {!q.done &&
                    (isNow ? (
                      <Button size="sm" variant="secondary" iconRight={<ArrowRight />} onClick={() => navigate(q.route)}>
                        开始
                      </Button>
                    ) : (
                      <IconButton label={`打开：${q.title}`} size="sm" onClick={() => navigate(q.route)}>
                        <ArrowRight />
                      </IconButton>
                    ))}
                </span>
              </li>
            )
          })}
        </ul>
      )}
      {items.length > 0 &&
        data.dailyLimit !== 'all' &&
        data.tasks.data?.some(t => t.is_carryover && t.status !== 'completed') && (
          <p className={s.queueHint}>
            未完成路线内容会停留在当前进度，不会持续堆积；完成当前几项后会自动衔接后续内容。
          </p>
        )}
    </Section>
    </>
  )
}

/* ============================================================================
   Drafts — coach proposals that write nothing until confirmed
   ========================================================================== */
function Drafts({ data, onCite, compact = false }: { data: Data; onCite: (n: number) => void; compact?: boolean }) {
  const qc = useQueryClient()
  const [state, setState] = useState<Record<string, 'busy' | 'committed' | 'gone'>>({})
  const visible = data.draftCards.filter(d => state[d.id] !== 'gone')

  const confirm = async (d: DraftCard) => {
    setState(p => ({ ...p, [d.id]: 'busy' }))
    const res = await executeAgentAction(d.actionId)
    if (!res) {
      setState(p => {
        const n = { ...p }
        delete n[d.id]
        return n
      })
      toast.error('写入没有成功', { description: '建议可能已经变化，刷新后再试一次。' })
      return
    }
    setState(p => ({ ...p, [d.id]: 'committed' }))
    void recordAgentActionFeedback(d.actionId, { outcome: 'accepted' })
    void qc.invalidateQueries({ queryKey: qk.dailyTasks(data.today) })
    void qc.invalidateQueries({ queryKey: qk.goalContext() })
  }

  const dismiss = (d: DraftCard) => {
    setState(p => ({ ...p, [d.id]: 'gone' }))
    void recordAgentActionFeedback(d.actionId, { outcome: 'dismissed' })
  }

  if (!data.draftsLoading && data.draftCards.length === 0) return null

  const list = (
    <div className={s.drafts}>
      {data.draftsLoading && data.draftCards.length === 0 && <Skeleton height={118} radius={12} />}
      {!data.draftsLoading && visible.length === 0 && (
        <p className={s.helloSub} style={{ margin: 0, fontSize: 'var(--mx-type-meta)' }}>
          都处理完了。新的建议会出现在这里。
        </p>
      )}
      {visible.map(d => {
        const st = state[d.id]
        return (
          <article key={d.id} className={s.draft} data-state={st}>
            <div className={s.draftTop}>
              <span className={s.draftKind}>{st === 'committed' ? trf('已写入{0}', [tr(d.kind)]) : trf('{0}草案', [tr(d.kind)])}</span>
              <span className={s.draftFrom}>来自今天的分析</span>
              {d.cites.length > 0 && (
                <span className={s.draftCites}>
                  {d.cites.map(c => (
                    <Cite key={c} n={c} onClick={() => onCite(c)} />
                  ))}
                </span>
              )}
            </div>
            <h4 className={s.draftTitle}>{d.title}</h4>
            <p className={s.draftBody}>{d.body}</p>
            <div className={s.draftActions}>
              {st === 'committed' ? (
                <span className={s.stamp}>
                  <Check aria-hidden />
                  已确认
                </span>
              ) : (
                <>
                  <Button size="sm" variant="primary" icon={<Check />} loading={st === 'busy'} onClick={() => void confirm(d)}>
                    确认写入
                  </Button>
                  <span className={s.spacer} />
                  <IconButton label="不需要" size="sm" disabled={st === 'busy'} onClick={() => dismiss(d)}>
                    <X />
                  </IconButton>
                </>
              )}
            </div>
          </article>
        )
      })}
    </div>
  )

  if (compact) return list

  return (
    <Section title="待你确认" meta="教练的建议，确认后才会写入">
      {list}
    </Section>
  )
}

/* ============================================================================
   Quote — a single line, in the serif voice
   ========================================================================== */
function DailyQuote({ data }: { data: Data }) {
  const q = data.quote.data
  if (!q?.content) return null
  return (
    <blockquote className={s.quote}>
      <MotivationQuoteContent quote={q} author />
    </blockquote>
  )
}
