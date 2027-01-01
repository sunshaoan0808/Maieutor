import { lazy, Suspense, useEffect, useMemo, useRef, useState } from 'react'
import { taskSourceRef, taskSourceText } from '../goals/taskSourceLink'
import { Link, useNavigate } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArrowRight,
  Bookmark,
  BookOpenCheck,
  Check,
  ChevronRight,
  Plus,
  RefreshCw,
  Target,
  X,
} from 'lucide-react'
import {
  ActionStrip,
  Button,
  Cite,
  IconButton,
  Notice,
  Skeleton,
  toast,
  useSoftReveal,
} from '../../ui'
import { MotivationQuoteContent } from '../../ui/MotivationQuoteContent'
import { useAuthStore } from '../../stores/authStore'
import { formatFullDay, parseServerTime } from '../../lib/dates'
import { executeAgentAction, recordAgentActionFeedback } from '../../services/agentApi'
import { listProjects } from '../../services/conversationApi'
import { listGoals, updateGoalTask } from '../../services/goalApi'
import { getLearningRoadmap } from '../../services/learningRoadmapApi'
import { getPlan, savePlan } from '../../services/planApi'
import { getDailyStats } from '../../services/pomodoroApi'
import { studyTaskRoute } from '../../services/studyEntry'
import { getReviewSummary } from '../../services/reviewApi'
import { ApiRequestError } from '../../services/apiClient'
import { usePageChrome, useShell } from '../../app/shell/shellStore'
import { qk, invalidateToday } from '../../app/queryClient'
import type { OfflineGoalTaskItem } from '../../hooks/useOfflineGoalTasks'
import { asEvaluationTask, isPilotGateError, requiresTaskEvaluation } from '../learning/taskEvaluation'
import { appendTasks, checklistOf, toggleLine } from '../plans/planModel'
import { useCompanion } from '../companion/companionStore'
import { TodayDataNotices } from './TodayDataNotices'
import { CoachSuggestion, todayCoachSuggestion } from './CoachSuggestion'
import { LearningHandoff } from './LearningHandoff'
import { NoteMorningProbeCard } from './NoteMorningProbeCard'
import {
  getTodayHighlights,
  getTodayPrimaryAction,
  type TodayHighlightItem,
  type TodayPrimaryActionResponse,
} from '../../services/todayApi'
import {
  getP1BehaviorSummary,
  type P1BehaviorSummaryResponse,
} from '../../services/questionDistillationApi'
import { CourseCard, courseEntryPath } from '../courses/CourseCard'
import { ChallengeEntryCard } from '../learning/ChallengeEntryCard'
import { tr, trf } from '../../i18n'
import {
  prioritizeDailyTasks,
  useTodayData,
  type DraftCard,
} from './useTodayData'
import type { UseQueryResult } from '@tanstack/react-query'
import type { ReviewSummary } from '../../services/reviewApi'
import s from './today.module.css'

const TASK_MARKER_RE = /<!--\s*task:(\d+):v\d+\s*-->/

const LazyStudyHeatmap = lazy(() =>
  import('./StudyHeatmap').then(module => ({ default: module.StudyHeatmap })),
)
const LazyEvidencePanel = lazy(() =>
  import('./EvidencePanel').then(module => ({ default: module.EvidencePanel })),
)
const LazyEvalDialog = lazy(() =>
  import('../learning/EvalDialog').then(module => ({ default: module.EvalDialog })),
)

type Data = ReturnType<typeof useTodayData>

function StudyHeatmapFallback() {
  return (
    <section className={s.bentoCard} aria-label={tr('近一月学习热力图')}>
      <div className={s.cardHead}>
        <div className={s.cardTitleWrap}>
          <h2 className={s.cardTitle}>{tr('近一月学习')}</h2>
        </div>
      </div>
      <div className={s.heatmapBody} aria-hidden="true">
        <div className={s.heatmapWeekdays} style={{ visibility: 'hidden' }}>
          {Array.from({ length: 7 }, (_, i) => <span key={i}>·</span>)}
        </div>
        <div className={s.heatmapGrid}>
          {Array.from({ length: 35 }, (_, i) => (
            <span key={i} className={s.heatmapCell} data-level="0" />
          ))}
        </div>
        <div className={s.heatmapLegend} style={{ visibility: 'hidden' }}>
          <span>{tr('少')}</span>
          {[0, 1, 2, 3, 4].map(lvl => (
            <i key={lvl} className={s.heatmapLegendBox} data-level={lvl} />
          ))}
          <span>{tr('多')}</span>
        </div>
      </div>
    </section>
  )
}

function EvidencePanelFallback() {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12, padding: 16 }}>
      <Skeleton height={24} width="42%" radius={6} />
      <Skeleton height={34} radius={999} />
      <Skeleton height={82} radius={12} />
      <Skeleton height={82} radius={12} />
    </div>
  )
}

/* ============================================================================
   Page
   ========================================================================== */
export function TodayPage() {
  const userId = useAuthStore(st => st.user?.id)
  const data = useTodayData()
  const qc = useQueryClient()
  const navigate = useNavigate()
  const [activeCite, setActiveCite] = useState<number | null>(null)

  const coursesData = data.courses?.data
  const primaryCourse = coursesData
    ? coursesData.courses.find(course => course.goal_id === coursesData.primary_goal_id) ?? coursesData.courses[0]
    : undefined
  const challengeChapter = primaryCourse?.current_chapter ?? primaryCourse?.next_chapter ?? null
  const nextAction = data.nextAction?.data ?? null

  const heatmap = useQuery({
    queryKey: qk.pomodoroDaily(35),
    queryFn: () => getDailyStats(35),
    enabled: userId != null && data.secondaryReady,
    staleTime: 60_000,
  })
  const todayPlan = useQuery({
    queryKey: ['plans', 'day', data.today],
    queryFn: () => getPlan(data.today),
    enabled: userId != null,
    staleTime: 60_000,
  })
  const activeGoals = useQuery({
    queryKey: [...qk.goals, 'active'],
    queryFn: () => listGoals('active'),
    enabled: userId != null && data.secondaryReady,
    staleTime: 60_000,
  })
  const chatProjects = useQuery({
    queryKey: qk.projects,
    queryFn: () => listProjects(),
    enabled: userId != null && data.secondaryReady,
    staleTime: 60_000,
  })
  const roadmap = useQuery({
    queryKey: ['learning-roadmap', 'auto'],
    queryFn: () => getLearningRoadmap('auto'),
    enabled: userId != null && data.secondaryReady,
    staleTime: 60_000,
  })
  const nudges = useQuery({
    queryKey: ['today', 'coach-suggestion', userId],
    queryFn: async () => {
      const { listCoachNudges } = await import('../../services/coachApi')
      return listCoachNudges(undefined, 30)
    },
    enabled: userId != null && data.secondaryReady,
    staleTime: 60_000,
    refetchOnWindowFocus: true,
  })
  const p1Behavior = useQuery<P1BehaviorSummaryResponse | null>({
    queryKey: qk.p1BehaviorSummary(),
    enabled: userId != null && data.secondaryReady && typeof getP1BehaviorSummary === 'function',
    staleTime: 30_000,
    retry: false,
    queryFn: async () => {
      if (typeof getP1BehaviorSummary !== 'function') return null
      try {
        return await getP1BehaviorSummary({ quiet: true })
      } catch {
        return null
      }
    },
  })
  const hasCoachSuggestion = Boolean(
    todayCoachSuggestion(nudges.data ?? null)
    || p1Behavior.data?.proactive_suggestion?.eligible,
  )

  // Server-side primary action from /api/today/primary-action
  const primaryActionQuery = useQuery<TodayPrimaryActionResponse, Error>({
    queryKey: ['today', 'primary-action', userId],
    queryFn: () => getTodayPrimaryAction({}),
    enabled: userId != null && data.secondaryReady,
    staleTime: 60_000,
    refetchOnWindowFocus: true,
  })
  const primaryAction = primaryActionQuery.data?.primary_action ?? null

  const todayHighlights = useQuery({
    queryKey: ['today', 'highlights', userId],
    queryFn: () => getTodayHighlights(5),
    enabled: userId != null && data.secondaryReady,
    staleTime: 60_000,
    retry: false,
  })

  // Review summary: cards, wrong questions, tasks
  const reviewSummary = useQuery({
    queryKey: ['review', 'summary'],
    queryFn: getReviewSummary,
    enabled: userId != null && data.secondaryReady,
    staleTime: 60_000,
    refetchOnWindowFocus: true,
  })

  const activeDaysCount = useMemo(
    () => (heatmap.data ?? []).filter(d => (d?.total_minutes ?? 0) > 0).length,
    [heatmap.data],
  )

  const setAsideOpen = useShell(st => st.setAsideOpen)
  const asideOpen = useShell(st => st.asideOpen)
  const openCite = (n: number) => {
    setActiveCite(n)
    setAsideOpen(true)
  }

  const aside = useMemo(
    () => (asideOpen ? (
      <Suspense fallback={<EvidencePanelFallback />}>
        <LazyEvidencePanel
          sources={data.sources}
          active={activeCite}
          onActive={setActiveCite}
          memories={data.memories}
          candidates={data.candidates.data ?? []}
        />
      </Suspense>
    ) : (
      // 面板关闭时只保留占位节点：RightUtilityRail 靠 chrome.aside 显示「依据」按钮，
      // 但不应在首屏就下载 EvidencePanel chunk。
      <span hidden />
    )),
    [asideOpen, data.sources, activeCite, data.memories, data.candidates.data],
  )

  usePageChrome({
    title: '今天',
    aside,
    asideLabel: '依据',
  })

  const pageRef = useRef<HTMLDivElement | null>(null)
  useSoftReveal(pageRef, [data.loading])
  const primaryTitle = data.plan.candidates[0]?.title ?? data.ctx.data?.active_goal?.title ?? null
  const setCompanionContext = useCompanion(st => st.setContext)
  useEffect(() => {
    setCompanionContext(primaryTitle)
    return () => setCompanionContext(null)
  }, [primaryTitle, setCompanionContext])

  if (data.error) {
    return (
      <div className={s.page}>
        <TopHeader data={data} activeDays={activeDaysCount} />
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

  // Render the primary card at the top - either CourseCard with primaryAction or standalone primary action card
  const renderPrimaryCard = () => {
    // A course outage must not hide an independently loaded retest.
    if (data.courses?.isError && !primaryAction) return null

    if (data.courses?.isLoading && !primaryAction) {
      return <Skeleton height={172} radius={18} />
    }
    
    if (primaryCourse) {
      return (
        <CourseCard
          course={primaryCourse}
          nextAction={nextAction}
          onContinue={() => navigate(nextAction?.target || courseEntryPath(primaryCourse))}
          primaryAction={primaryAction}
        />
      )
    }
    
    if (primaryAction) {
      // No course but server has primary action - render primary action card
      return (
        <section className={s.bentoCard} aria-label={tr('今日主行动')}>
          <div className={s.cardHead}>
            <div className={s.cardTitleWrap}>
              <Target size={16} aria-hidden />
              <h2 className={s.cardTitle}>{tr('今日主行动')}</h2>
            </div>
          </div>
          <div className={s.primaryActionBody}>
            <p className={s.primaryActionTitle}>{primaryAction.title}</p>
            <p className={s.primaryActionReason}>{primaryAction.handoff}</p>
            <div className={s.primaryActionMeta}>
              {primaryAction.badge && <span className={s.badge}>{primaryAction.badge}</span>}
              {primaryAction.estimated_minutes && (
                <span className={s.metaItem}>
                  <span className="mx-num">{primaryAction.estimated_minutes}</span> {tr('分钟')}
                </span>
              )}
            </div>
            <div className={s.primaryActionCta}>
              <Button
                size="sm"
                variant="primary"
                iconRight={<ArrowRight size={12} />}
                onClick={() => navigate(primaryAction.route)}
              >
                {primaryAction.cta}
              </Button>
            </div>
          </div>
        </section>
      )
    }
    
    // No course and no primary action
    return (
      <section className={s.bentoCard} aria-label={tr('主课程')}>
        <div className={s.cardHead}>
          <div className={s.cardTitleWrap}>
            <Target size={16} aria-hidden />
            <h2 className={s.cardTitle}>{tr('还没有课程')}</h2>
          </div>
        </div>
        <p className={s.helloSub}>{tr('建第一门课，从一本资料开始。')}</p>
        <Button
          size="sm"
          variant="editorial"
          iconRight={<ArrowRight size={12} />}
          onClick={() => navigate(nextAction?.target || '/materials')}
        >
          {tr('去资料库建第一门课')}
        </Button>
      </section>
    )
  }

  return (
    <div ref={pageRef} className={s.page}>
      <TopHeader data={data} activeDays={activeDaysCount} />
      <TodayDataNotices data={data} />

      <div className={s.bentoGrid} data-reveal>
        <div className={s.colMain}>
          {renderPrimaryCard()}
        </div>
      </div>

      <Suspense fallback={null}>
        <NoteMorningProbeCard />
      </Suspense>

      <details className={s.focusMore} open>
        <summary className={s.focusMoreSummary}>
          <span>{tr('今日其他')}</span>
          <span className={s.focusMoreHint}>{tr('任务、复习与学习数据')}</span>
        </summary>
        <div className={s.focusMoreBody}>
          <div className={s.bentoGrid}>
            <div className={s.colMain}>
              {challengeChapter && (
            <ChallengeEntryCard
              chapterId={challengeChapter.id}
              chapterTitle={challengeChapter.title}
              variant="today"
            />
          )}

          <TodayTasksCard
            data={data}
            planContent={todayPlan.data?.content ?? ''}
            planVersion={todayPlan.data?.version ?? 0}
            planLoading={todayPlan.isLoading}
            onPlanSaved={saved => {
              qc.setQueryData(['plans', 'day', data.today], saved)
              void qc.invalidateQueries({
                predicate: q => q.queryKey[0] === 'plans' && q.queryKey[1] !== 'day',
              })
            }}
            reviewSummary={reviewSummary}
          />

          <TodayHighlightsCard items={todayHighlights.data?.items ?? []} />

          {(hasCoachSuggestion || data.draftCards.length > 0) && (
            <div id="drafts" className={s.proposals}>
              <CoachSuggestion p1Suggestion={p1Behavior.data?.proactive_suggestion ?? null} />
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
          )}
        </div>
        </div>

        <div className={s.colSide}>
          {data.secondaryReady ? (
            <Suspense fallback={<StudyHeatmapFallback />}>
              <LazyStudyHeatmap
                days={heatmap.data ?? []}
                today={data.today}
                loading={heatmap.isLoading}
              />
            </Suspense>
          ) : (
            <StudyHeatmapFallback />
          )}
          <ProjectProgressCard
            goals={activeGoals.data ?? []}
            projects={(chatProjects.data ?? []).filter(p => !p.is_archived)}
            roadmap={roadmap.data ?? null}
            activeGoalCtx={data.ctx.data?.active_goal ?? null}
            loading={!data.secondaryReady || activeGoals.isLoading || chatProjects.isLoading}
          />
        </div>
      </div>

      <div className={s.handoffWrap} data-reveal>
        <ActionStrip
          tone="ink"
          icon={<Bookmark size={16} />}
          title={tr('今日学习交接')}
          detail={tr('记录今日断点，明天直接从这里续学')}
          action={<LearningHandoff />}
          className={s.handoffStrip}
        />
      </div>
      </details>
    </div>
  )
}

function TodayHighlightsCard({ items }: { items: TodayHighlightItem[] }) {
  const visible = items.slice(0, 5)
  if (visible.length === 0) return null

  return (
    <section className={s.bentoCard} aria-label={tr('今日回顾')} style={{ maxWidth: '100%' }}>
      <div className={s.cardHead}>
        <div className={s.cardTitleWrap}>
          <h2 className={s.cardTitle}>{tr('今日回顾')}</h2>
          <span className={s.cardMeta}>{trf('最近 {0} 条高亮', [visible.length])}</span>
        </div>
      </div>
      <ul className={s.projList}>
        {visible.map(item => {
          const href = item.chapter_id != null
            ? `/materials?id=${item.material_id}&chapter=${item.chapter_id}`
            : `/materials?id=${item.material_id}`
          return (
            <li key={item.id} style={{ minWidth: 0, maxWidth: '100%' }}>
              <Link to={href} className={s.projRow} style={{ maxWidth: '100%' }}>
                <span
                  style={{
                    display: '-webkit-box',
                    WebkitLineClamp: 2,
                    WebkitBoxOrient: 'vertical',
                    overflow: 'hidden',
                    overflowWrap: 'anywhere',
                    wordBreak: 'break-word',
                    color: 'var(--mx-text)',
                    fontSize: 'var(--mx-type-meta)',
                    lineHeight: 1.5,
                  }}
                >
                  {item.quote}
                </span>
                {item.material_title && (
                  <span className={s.projMeta} style={{ display: 'block', marginTop: '0.25rem' }}>
                    {item.material_title}
                  </span>
                )}
              </Link>
            </li>
          )
        })}
      </ul>
    </section>
  )
}

/* ============================================================================
   Top Header — editorial serif date anchor + quiet quote + typographic metrics
   ========================================================================== */
function TopHeader({ data, activeDays }: { data: Data; activeDays: number }) {
  const navigate = useNavigate()
  const q = data.quote.data
  const studyMinutes = Math.round(data.dashboard.data?.today_study_minutes ?? 0)
  const dueReviews = data.dashboard.data?.due_review_count ?? 0
  const dueCards = (data.dashboard.data as { due_card_count?: number } | undefined)?.due_card_count ?? 0

  return (
    <header className={s.topBar}>
      <div className={s.topMain}>
        <h1 className={s.topDateHeading}>{formatFullDay(data.today)}</h1>
        {q?.content && (
          <blockquote className={s.topQuote}>
            <MotivationQuoteContent quote={q} author />
          </blockquote>
        )}
      </div>

      <div className={s.topMetrics}>
        {studyMinutes > 0 && (
          <div className={s.metricItem}>
            <span className={s.metricLabel}>{tr('今日专注')}</span>
            <strong className={`${s.metricValue} mx-num`}>{trf('{0} 分钟', [studyMinutes])}</strong>
          </div>
        )}
        {activeDays > 0 && (
          <div className={s.metricItem}>
            <span className={s.metricLabel}>{tr('近月活跃')}</span>
            <strong className={`${s.metricValue} mx-num`}>{trf('{0} 天', [activeDays])}</strong>
          </div>
        )}
        {dueReviews > 0 && (
          <Link to="/review" className={`${s.metricItem} ${s.metricLink}`}>
            <span className={s.metricLabel}>{tr('待复习')}</span>
            <strong className={`${s.metricValue} ${s.metricEvidence} mx-num`}>{trf('{0} 项', [dueReviews])}</strong>
          </Link>
        )}
        {dueCards > 0 && (
          <Link to="/anki" className={`${s.metricItem} ${s.metricLink}`}>
            <span className={s.metricLabel}>{tr('记忆卡')}</span>
            <strong className={`${s.metricValue} ${s.metricEvidence} mx-num`}>{trf('{0} 张', [dueCards])}</strong>
          </Link>
        )}
        <Button
          size="sm"
          variant="editorial"
          aria-label={tr('查看学习路线')}
          iconRight={<ArrowRight size={13} />}
          onClick={() => navigate('/roadmap')}
        >
          {tr('学习路线')}
        </Button>
      </div>
    </header>
  )
}

/* ============================================================================
   TodayTasksCard — unified today tasks + inline quick-add synced to Calendar
   ========================================================================== */
function TodayTasksCard({
  data,
  planContent,
  planVersion,
  planLoading,
  onPlanSaved,
  reviewSummary,
}: {
  data: Data
  planContent: string
  planVersion: number
  planLoading: boolean
  onPlanSaved: (saved: { date: string; content: string; version?: number }) => void
  reviewSummary: UseQueryResult<ReviewSummary, Error>
}) {
  const navigate = useNavigate()
  const askCoach = useCompanion(st => st.askAbout)
  const qc = useQueryClient()
  const [newTask, setNewTask] = useState('')
  const [savingPlan, setSavingPlan] = useState(false)
  const [pendingTaskId, setPendingTaskId] = useState<number | null>(null)
  const [evalTask, setEvalTask] = useState<OfflineGoalTaskItem | null>(null)

  const goalTasks = useMemo(
    () => prioritizeDailyTasks(data.tasks.data ?? []),
    [data.tasks.data],
  )
  const goalTaskIds = useMemo(() => new Set(goalTasks.map(t => t.id)), [goalTasks])

  // Markdown checklist items created in Today or Plans; hide duplicates already backed by goalTasks.
  const planTasks = useMemo(() => {
    const rawLines = planContent.split('\n')
    return checklistOf(planContent).filter(item => {
      const m = TASK_MARKER_RE.exec(rawLines[item.line] ?? '')
      return !(m && goalTaskIds.has(Number(m[1])))
    })
  }, [planContent, goalTaskIds])

  const totalCount = goalTasks.length + planTasks.length
  const doneCount =
    goalTasks.filter(t => t.status === 'completed').length +
    planTasks.filter(t => t.done).length
  const overdueCount = useMemo(
    () => (data.goalTasks?.data ?? data.tasks.data ?? []).filter(t =>
      t.status !== 'completed'
      && typeof t.planned_date === 'string'
      && t.planned_date.slice(0, 10) < data.today,
    ).length,
    [data.goalTasks?.data, data.tasks.data, data.today],
  )

  const persistPlanUpdate = async (buildNext: (currentContent: string) => string) => {
    if (savingPlan) return
    setSavingPlan(true)
    try {
      const saved = await savePlan(data.today, buildNext(planContent), planVersion)
      onPlanSaved(saved)
    } catch (error) {
      if (error instanceof ApiRequestError && error.status === 409) {
        try {
          const fresh = await getPlan(data.today)
          const saved = await savePlan(data.today, buildNext(fresh.content), fresh.version ?? 0)
          onPlanSaved(saved)
          return
        } catch (retryErr) {
          toast.error(retryErr instanceof Error ? retryErr.message : '同步今日任务失败')
          return
        }
      }
      toast.error(error instanceof Error ? error.message : '同步今日任务失败')
    } finally {
      setSavingPlan(false)
    }
  }

  const handleAddTask = async () => {
    const clean = newTask.trim()
    if (!clean || savingPlan) return
    await persistPlanUpdate(current => appendTasks(current, [clean]))
    setNewTask('')
  }

  const toggleGoalTask = async (taskId: number, skipEvaluation = false) => {
    const task = goalTasks.find(t => t.id === taskId)
    if (!task) return
    const nextStatus = task.status === 'completed' ? 'pending' : 'completed'
    if (nextStatus === 'completed' && !skipEvaluation && requiresTaskEvaluation(task)) {
      setEvalTask(asEvaluationTask(task))
      return
    }
    setPendingTaskId(taskId)
    try {
      await updateGoalTask(taskId, { status: nextStatus })
      await Promise.all([
        qc.invalidateQueries({ queryKey: qk.dailyTasks(data.today) }),
        qc.invalidateQueries({ queryKey: qk.dashboard }),
        qc.invalidateQueries({ queryKey: qk.goalContext() }),
        qc.invalidateQueries({ queryKey: ['plans', 'day', data.today] }),
      ])
    } catch (error) {
      if (isPilotGateError(error)) {
        setEvalTask(asEvaluationTask(task))
        toast.info('先完成试点验收，80 分以上才记为完成')
      } else {
        toast.error(error instanceof Error ? error.message : '更新任务失败')
      }
    } finally {
      setPendingTaskId(null)
    }
  }

  return (
    <>
      {evalTask && (
        <Suspense fallback={null}>
          <LazyEvalDialog
            open
            task={evalTask}
            onOpenChange={open => { if (!open) setEvalTask(null) }}
            onEvaluated={() => { void invalidateToday(qc) }}
            onSkip={async () => {
              if (evalTask._serverId != null) {
                await toggleGoalTask(evalTask._serverId, true)
              }
            }}
          />
        </Suspense>
      )}

      <section className={`${s.bentoCard} ${s.tasksCard}`} aria-label={tr('今日任务')}>
        <div className={s.cardHead}>
          <div className={s.cardTitleWrap}>
            <h2 className={s.cardTitle}>{tr('今日任务')}</h2>
            {totalCount > 0 && (
              <span className={s.cardMeta}>
                <span className="mx-num">{doneCount}</span> / <span className="mx-num">{totalCount}</span> {tr('已完成')}
              </span>
            )}
          </div>
          <Link to={`/plans?date=${data.today}`} className={s.cardActionLink}>
            <span>{tr('日历计划')}</span>
            <ArrowRight size={13} aria-hidden />
          </Link>
        </div>

        <form
          className={s.taskAddForm}
          data-has-value={newTask.trim() ? 'true' : undefined}
          onSubmit={e => {
            e.preventDefault()
            void handleAddTask()
          }}
        >
          <Plus size={15} className={s.taskAddIcon} aria-hidden />
          <input
            type="text"
            className={s.taskAddInput}
            placeholder={tr('写下今天要做的事，回车同步到日历…')}
            aria-label={tr('新增今日任务')}
            value={newTask}
            disabled={savingPlan}
            onChange={e => setNewTask(e.target.value)}
          />
          <button
            type="submit"
            className={s.taskAddSubmit}
            disabled={savingPlan || !newTask.trim()}
            aria-label={tr('添加今日任务')}
          >
            {tr('添加')}
          </button>
        </form>

        {overdueCount > 0 && (
          <div className={s.taskOverdue}>
            <span>{trf('{0} 项逾期任务', [overdueCount])}</span>
            <Button size="sm" variant="editorial" iconRight={<ArrowRight size={12} />} onClick={() => navigate('/plans')}>
              {tr('去课程计划')}
            </Button>
          </div>
        )}

        {data.tasks.isLoading || (planLoading && totalCount === 0) ? (
          <div className={s.skelStack}>
            {[0, 1, 2].map(i => (
              <Skeleton key={i} height={38} radius={8} />
            ))}
          </div>
        ) : totalCount === 0 ? (
          <div className={s.taskEmptyState}>
            <p className={s.taskEmpty}>
              {tr('今天还没有安排任务。在上方直接输入，即可同步到日历计划。')}
            </p>
            <div className={s.taskEmptyLinks}>
              <Button size="sm" variant="editorial" iconRight={<ArrowRight size={12} />} onClick={() => navigate('/materials')}>
                {tr('去资料库选一篇')}
              </Button>
              <Button size="sm" variant="editorial" iconRight={<ArrowRight size={12} />} onClick={() => navigate('/pomodoro')}>
                {tr('开启一段专注')}
              </Button>
            </div>
          </div>
        ) : (
          <ul className={s.taskList}>
            {goalTasks.map(task => {
              const done = task.status === 'completed'
              const source = taskSourceRef(task)
              return (
                <li key={`goal-${task.id}`} className={`${s.taskRow} ${s.taskRowInteractive}`} data-done={done || undefined}>
                  <button
                    type="button"
                    className={s.taskCheck}
                    aria-label={done ? trf('取消完成：{0}', [task.title]) : trf('标记完成：{0}', [task.title])}
                    disabled={pendingTaskId === task.id}
                    onClick={() => void toggleGoalTask(task.id)}
                  >
                    {done && <Check size={12} aria-hidden />}
                  </button>
                  <button
                    type="button"
                    className={s.taskRowMainBtn}
                    aria-label={trf('打开：{0}', [task.title])}
                    onClick={() => navigate(studyTaskRoute(task))}
                  >
                    <span className={s.taskBody}>
                      <span className={s.taskTitle}>{task.title}</span>
                      {task.chapter_title && (
                        <span className={s.taskSub}>{task.chapter_title}</span>
                      )}
                    </span>
                    <ArrowRight size={14} className={s.taskRowArrow} aria-hidden />
                  </button>
                  {source && (
                    <Link
                      className={s.taskSourceLink}
                      to={source.to}
                      title={taskSourceText(task)}
                      aria-label={`${taskSourceText(task)}：${task.title}`}
                    >
                      原文{source.page ? ` P${source.page}` : ''} ↗
                    </Link>
                  )}
                </li>
              )
            })}

            {planTasks.map(item => (
              <li key={`plan-${item.line}`} className={s.taskRow} data-done={item.done || undefined}>
                <button
                  type="button"
                  className={s.taskCheck}
                  aria-label={item.done ? trf('取消完成：{0}', [item.title]) : trf('标记完成：{0}', [item.title])}
                  disabled={savingPlan}
                  onClick={() => void persistPlanUpdate(current => toggleLine(current, item.line))}
                >
                  {item.done && <Check size={12} aria-hidden />}
                </button>
                <span className={s.taskBody}>
                  <span className={s.taskTitle}>{item.title}</span>
                </span>
              </li>
            ))}
          </ul>
        )}

        {(() => {
          // Use review summary from API with fallback to existing due_review_count
          const summary = reviewSummary.data
          const cardsDue = summary?.cards_due ?? 0
          const wrongDue = summary?.wrong_due ?? 0
          const tasksDue = summary?.tasks_due ?? 0
          const fallbackDue = data.reviews.data?.length ?? data.dashboard.data?.due_review_count ?? 0

          // If API failed and we have fallback, distribute fallback to tasks (safest)
          const effectiveCards = cardsDue || 0
          const effectiveWrong = wrongDue || 0
          const effectiveTasks = tasksDue || (reviewSummary.isError ? fallbackDue : 0)

          // Use the same day and time zone as the server's dashboard counts.
          const zone = data.dashboard.data?.time_zone || 'UTC'
          const dayFormat = new Intl.DateTimeFormat('sv-SE', {
            timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit',
          })
          const learningDay = data.dashboard.data?.today || dayFormat.format(new Date())
          const completedChapterTasks = goalTasks.filter(t => {
            if (t.status !== 'completed' || !t.chapter_id || !t.chapter_title || !t.completed_at) return false
            const date = parseServerTime(t.completed_at)
            return date != null && Number.isFinite(date.getTime()) && dayFormat.format(date) === learningDay
          })
          // 去重：取最近完成的一个
          let reviewChip: React.ReactNode = null
          if (completedChapterTasks.length > 0) {
            const latest = completedChapterTasks.reduce((a, b) =>
              new Date(a.completed_at ?? 0) > new Date(b.completed_at ?? 0) ? a : b
            )
            reviewChip = (
              <Button
                key={`review-${latest.chapter_id}`}
                className={s.reviewChip}
                variant="editorial"
                onClick={() => {
                  const materialTitle = data.courses.data?.courses
                    ?.find(c => c.material_id != null && c.material_id === latest.material_id)?.material_title ?? ''
                  const prompt = [
                    `我刚刚学完这一课，帮我复盘。`,
                    `本章：${latest.chapter_title}${materialTitle ? `（${materialTitle}）` : ''}`,
                  ].join('\n')
                  askCoach(prompt)
                }}
              >
                <BookOpenCheck size={14} aria-hidden />
                <span className={s.reviewChipText}>{trf('复盘 · {0}', [latest.chapter_title])}</span>
                <ChevronRight size={14} aria-hidden />
              </Button>
            )
          }

          if (effectiveCards === 0 && effectiveWrong === 0 && effectiveTasks === 0 && !reviewChip) {
            return null
          }

          const totalDue = typeof summary?.total_due === 'number' ? summary.total_due : null

          return (
            <>
              {totalDue != null && totalDue > 0 && (
                <div className={s.reviewTotal} aria-label={tr('复习汇总')}>
                  {trf('共 {0} 项到期', [totalDue])}
                </div>
              )}
            <div className={s.reviewChips} role="list" aria-label={tr('到期复习')}>{
              effectiveCards > 0 && (
                <Link
                  to="/anki"
                  className={s.reviewChip}
                  role="listitem"
                  aria-label={trf('到期记忆卡 {0} 张', [effectiveCards])}
                >
                  <BookOpenCheck size={14} aria-hidden />
                  <span className={s.reviewChipText}>{trf('到期记忆卡 {0} 张', [effectiveCards])}</span>
                  <ChevronRight size={14} aria-hidden />
                </Link>
              )}
              {effectiveWrong > 0 && (
                <Link
                  to="/wrong-questions"
                  className={s.reviewChip}
                  role="listitem"
                  aria-label={trf('错题 {0} 道', [effectiveWrong])}
                >
                  <BookOpenCheck size={14} aria-hidden />
                  <span className={s.reviewChipText}>{trf('错题 {0} 道', [effectiveWrong])}</span>
                  <ChevronRight size={14} aria-hidden />
                </Link>
              )}
              {effectiveTasks > 0 && (
                <Link
                  to="/review"
                  className={s.reviewChip}
                  role="listitem"
                  aria-label={trf('复习任务 {0} 条', [effectiveTasks])}
                >
                  <BookOpenCheck size={14} aria-hidden />
                  <span className={s.reviewChipText}>{trf('复习任务 {0} 条', [effectiveTasks])}</span>
                  <ChevronRight size={14} aria-hidden />
                </Link>
              )}
              {reviewChip}
            </div>
            </>
          )
        })()}
      </section>
    </>
  )
}

/* ============================================================================
   ProjectProgressCard — concise project & goal progress overview
   ========================================================================== */
function ProjectProgressCard({
  goals,
  projects,
  roadmap,
  activeGoalCtx,
  loading,
}: {
  goals: Array<{ id: number; title: string; status: string }>
  projects: Array<{ id: number; name: string; color: string; conversation_count: number; material_ids?: number[] }>
  roadmap: {
    goal?: { id: number; title: string } | null
    summary?: { required_total: number; mastered: number }
  } | null
  activeGoalCtx: { id: number; title: string; progress?: { pending_task_count?: number } } | null
  loading: boolean
}) {
  const items = useMemo(() => {
    const out: Array<{
      key: string
      title: string
      to: string
      meta: string
      ratio: number | null
      color?: string
    }> = []
    const seenNames = new Set<string>()

    for (const g of goals) {
      seenNames.add(g.title.trim())
      let ratio: number | null = null
      let meta = tr('暂无进度')
      if (roadmap?.goal?.id === g.id && roadmap.summary && roadmap.summary.required_total > 0) {
        const mastered = roadmap.summary.mastered
        const total = roadmap.summary.required_total
        ratio = Math.min(1, Math.max(0, mastered / total))
        meta = `${mastered}/${total}`
      } else if (activeGoalCtx?.id === g.id && activeGoalCtx.progress?.pending_task_count != null) {
        const pending = activeGoalCtx.progress.pending_task_count
        meta = pending > 0 ? trf('待学 {0} 项', [pending]) : tr('已清空待办')
        ratio = pending === 0 ? 1 : 0
      }
      out.push({
        key: `goal-${g.id}`,
        title: g.title,
        to: roadmap?.goal?.id === g.id ? '/roadmap' : '/goals',
        meta,
        ratio,
      })
    }

    for (const p of projects) {
      if (seenNames.has(p.name.trim())) continue
      const materials = p.material_ids?.length ?? 0
      const convs = p.conversation_count ?? 0
      const hasAny = materials > 0 || convs > 0
      out.push({
        key: `proj-${p.id}`,
        title: p.name,
        to: `/coach?project=${p.id}`,
        meta: hasAny ? trf('{0} 资料 · {1} 对话', [materials, convs]) : tr('暂无进度'),
        ratio: null,
        color: p.color,
      })
    }

    return out.slice(0, 5)
  }, [goals, projects, roadmap, activeGoalCtx])

  return (
    <section className={s.bentoCard} aria-label={tr('项目进度')}>
      <div className={s.cardHead}>
        <div className={s.cardTitleWrap}>
          <h2 className={s.cardTitle}>{tr('项目进度')}</h2>
        </div>
        <Link to="/goals" className={s.cardActionLink}>
          <span>{tr('全部目标')}</span>
          <ArrowRight size={13} aria-hidden />
        </Link>
      </div>

      {loading ? (
        <div className={s.skelStack}>
          <Skeleton height={34} radius={8} />
          <Skeleton height={34} radius={8} />
        </div>
      ) : items.length === 0 ? (
        <div className={s.projEmpty}>
          <Target size={15} aria-hidden />
          <span>{tr('暂无进行中的项目，去「目标」或「对话」创建后会自动同步到这里。')}</span>
        </div>
      ) : (
        <ul className={s.projList}>
          {items.map(item => (
            <li key={item.key}>
              <Link to={item.to} className={s.projRow}>
                <div className={s.projTop}>
                  <span className={s.projNameWrap}>
                    {item.color && (
                      <i
                        className={s.projDot}
                        style={{ backgroundColor: item.color }}
                        aria-hidden="true"
                      />
                    )}
                    <span className={s.projName}>{item.title}</span>
                  </span>
                  <span className={s.projMeta}>{item.meta}</span>
                </div>
                {item.ratio !== null && (
                  <div className={s.projTrack} aria-hidden="true">
                    <div
                      className={s.projFill}
                      style={{ width: `${Math.round(item.ratio * 100)}%` }}
                    />
                  </div>
                )}
              </Link>
            </li>
          ))}
        </ul>
      )}
    </section>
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
    <section className={s.bentoCard} aria-label={tr('待你确认')}>
      <div className={s.cardHead}>
        <div className={s.cardTitleWrap}>
          <h2 className={s.cardTitle}>{tr('待你确认')}</h2>
          <span className={s.cardMeta}>{tr('教练的建议，确认后才会写入')}</span>
        </div>
      </div>
      {list}
    </section>
  )
}
