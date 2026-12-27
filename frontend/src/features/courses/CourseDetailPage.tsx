import { useMemo, type ReactNode } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { useMutation, useQueries, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArrowLeft, ArrowRight, BookOpenCheck, CalendarRange, ChartNoAxesColumn,
  Clock, GraduationCap, RefreshCw, TrendingUp,
} from 'lucide-react'
import { Button, Notice, Skeleton } from '../../ui'
import { usePageChrome } from '../../app/shell/shellStore'
import { qk } from '../../app/queryClient'
import {
  generateCourseOutcomes,
  getCourseHealth,
  getCourses,
  repairCourseCurriculum,
  type CourseItem,
} from '../../services/courseApi'
import { listGoalTasks, type GoalTaskItem } from '../../services/goalApi'
import { getTaskEvaluations, type OutputEvalResult } from '../../services/learningApi'
import { courseEntryPath } from './CourseCard'
import { PlansPage } from '../plans/PlansPage'
import { RoadmapPage } from '../roadmap/RoadmapPage'
import { formatDateTime } from '../../lib/dates'
import { tr, trf } from '../../i18n'
import s from './CourseDetailPage.module.css'

type CourseTab = 'learn' | 'roadmap' | 'plan' | 'eval'

const TAB_KEYS: CourseTab[] = ['learn', 'roadmap', 'plan', 'eval']

function parseTab(raw: string | null): CourseTab {
  return raw && (TAB_KEYS as string[]).includes(raw) ? raw as CourseTab : 'learn'
}

function tabItems(): Array<{ key: CourseTab; label: string; icon: ReactNode }> {
  return [
    { key: 'learn', label: tr('学习'), icon: <BookOpenCheck size={15} aria-hidden /> },
    { key: 'roadmap', label: tr('路线'), icon: <TrendingUp size={15} aria-hidden /> },
    { key: 'plan', label: tr('计划'), icon: <CalendarRange size={15} aria-hidden /> },
    { key: 'eval', label: tr('评估'), icon: <ChartNoAxesColumn size={15} aria-hidden /> },
  ]
}

function statusLabel(status: string): string {
  if (status === 'completed') return tr('已完成')
  if (status === 'in_progress') return tr('进行中')
  return tr('待学')
}

/** 课程 = 目标：/courses/:goalId 把 学习 / 路线 / 计划 / 评估 收拢成一页四个 tab。 */
export function CourseDetailPage() {
  const { goalId: goalIdParam } = useParams()
  const goalId = Number(goalIdParam)
  const navigate = useNavigate()
  const [params, setParams] = useSearchParams()
  const activeTab = parseTab(params.get('tab'))

  const courses = useQuery({ queryKey: qk.courses, queryFn: getCourses, staleTime: 60_000 })
  const course = useMemo(
    () => (courses.data?.courses ?? []).find(c => c.goal_id === goalId),
    [courses.data, goalId],
  )

  const tasksQuery = useQuery({
    queryKey: ['goal-tasks', goalId],
    queryFn: () => listGoalTasks(goalId),
    enabled: Number.isFinite(goalId) && goalId > 0,
    staleTime: 30_000,
  })

  usePageChrome({ title: course?.title ?? tr('课程') })

  const tasks = useMemo(() => tasksQuery.data ?? [], [tasksQuery.data])

  // 最近评估：只对最近 3 个已完成任务各查一次，避免 N+1。
  const completedRecent = useMemo(
    () => tasks
      .filter(t => t.status === 'completed')
      .sort((a, b) => b.id - a.id)
      .slice(0, 3),
    [tasks],
  )
  const evalQueries = useQueries({
    queries: completedRecent.map(task => ({
      queryKey: ['task-evaluations', task.id],
      queryFn: () => getTaskEvaluations(task.id),
      staleTime: 30_000,
      retry: false,
    })),
  })

  const setTab = (tab: CourseTab) => {
    const next = new URLSearchParams(params)
    if (tab === 'learn') next.delete('tab')
    else next.set('tab', tab)
    setParams(next, { replace: true })
  }

  if (courses.isPending) {
    return (
      <div className={s.wrap}>
        <div className={s.skeletonStack} role="status" aria-busy="true">
          <Skeleton height={104} radius={18} />
          <Skeleton height={36} radius={10} />
          <Skeleton height={160} radius={14} />
        </div>
      </div>
    )
  }

  if (courses.isError) {
    return (
      <div className={s.wrap}>
        <Notice tone="danger" title={tr('课程暂时没能加载')}>
          <Button variant="secondary" icon={<RefreshCw size={14} />} onClick={() => void courses.refetch()}>
            {tr('重试')}
          </Button>
        </Notice>
      </div>
    )
  }

  if (!course) {
    return (
      <div className={s.wrap}>
        <Notice title={tr('没有找到这门课程')}>
          <p>{tr('它可能已被删除，或者链接里的课程编号不对。')}</p>
          <Link to="/courses" className={s.back}>
            <ArrowLeft size={14} aria-hidden /> {tr('返回课程列表')}
          </Link>
        </Notice>
      </div>
    )
  }

  const { done, total, percent } = course.progress
  const tabs = tabItems()

  return (
    <div className={s.wrap}>
      <Link to="/courses" className={s.back}>
        <ArrowLeft size={14} aria-hidden /> {tr('我的课程')}
      </Link>

      <header className={s.head}>
        <div className={s.headMain}>
          <h1 className={s.title}>{course.title}</h1>
          <p className={s.meta}>
            <span>{total > 0 ? trf('已学 {0}/{1} 章', [done, total]) : tr('暂无章节')}</span>
            {course.deadline && <span>{trf('截止 {0}', [course.deadline.slice(0, 10)])}</span>}
          </p>
          <div
            className={s.track}
            role="progressbar"
            aria-label={tr('课程进度')}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={percent}
          >
            <div className={s.fill} style={{ width: `${percent}%` }} />
          </div>
        </div>
        <div className={s.headAction}>
          <Button
            variant="primary"
            icon={<GraduationCap size={15} aria-hidden />}
            onClick={() => navigate(courseEntryPath(course))}
          >
            {tr('继续学')}
          </Button>
        </div>
      </header>

      <nav className={s.tabs} role="tablist" aria-label={tr('课程内容')}>
        {tabs.map(tab => (
          <button
            key={tab.key}
            type="button"
            role="tab"
            id={`course-tab-${tab.key}`}
            aria-selected={activeTab === tab.key}
            aria-controls={`course-panel-${tab.key}`}
            className={`${s.tab} ${activeTab === tab.key ? s.tabActive : ''}`}
            onClick={() => setTab(tab.key)}
          >
            {tab.icon}
            <span>{tab.label}</span>
          </button>
        ))}
      </nav>

      <section
        className={s.panel}
        id={`course-panel-${activeTab}`}
        role="tabpanel"
        aria-labelledby={`course-tab-${activeTab}`}
      >
        {activeTab === 'learn' && (
          <LearnTab
            course={course}
            tasks={tasks}
            isPending={tasksQuery.isPending}
            isError={tasksQuery.isError}
            onRetry={() => void tasksQuery.refetch()}
            onContinue={() => navigate(courseEntryPath(course))}
          />
        )}
        {activeTab === 'roadmap' && <RoadmapPage embedded goalId={goalId} />}
        {activeTab === 'plan' && <PlansPage embedded />}
        {activeTab === 'eval' && (
          <EvalTab course={course} tasks={tasks} evalTargets={completedRecent} evalQueries={evalQueries} />
        )}
      </section>
    </div>
  )
}

/* ============================================================================
   学习 tab：本课任务清单（待学/进行中 → 已完成）
   ========================================================================== */

function LearnTab({
  course, tasks, isPending, isError, onRetry, onContinue,
}: {
  course: CourseItem
  tasks: GoalTaskItem[]
  isPending: boolean
  isError: boolean
  onRetry: () => void
  onContinue: () => void
}) {
  if (isPending) {
    return (
      <div className={s.skeletonStack} role="status" aria-busy="true">
        <Skeleton height={56} radius={12} />
        <Skeleton height={56} radius={12} />
        <Skeleton height={56} radius={12} />
      </div>
    )
  }

  if (isError) {
    return (
      <Notice tone="danger" title={tr('任务加载失败')}>
        <Button variant="secondary" icon={<RefreshCw size={14} />} onClick={onRetry}>
          {tr('重试')}
        </Button>
      </Notice>
    )
  }

  if (tasks.length === 0) {
    return (
      <div className={s.empty}>
        <Clock size={30} aria-hidden />
        <p>{tr('还没有学习任务')}</p>
        <p className={s.emptySub}>{tr('去「路线」确认学习路线，或去「计划」排一排节奏。')}</p>
      </div>
    )
  }

  const open = tasks.filter(t => t.status !== 'completed')
  const done = tasks.filter(t => t.status === 'completed')

  const renderGroup = (items: GoalTaskItem[], title: string) => {
    if (items.length === 0) return null
    return (
      <section className={s.group} aria-label={title}>
        <h2 className={s.groupTitle}>{title}</h2>
        <ul className={s.list}>
          {items.map(task => {
            const completed = task.status === 'completed'
            const title = (task.title || '').trim()
            const chapter = (task.chapter_title || '').trim()
            const showChapter = chapter !== '' && chapter !== title && !title.includes(chapter)
            return (
              <li key={task.id} className={s.row}>
                <div className={s.rowMain}>
                  <span className={s.rowTitle}>{task.title}</span>
                  {showChapter && <span className={s.rowChapter}>{chapter}</span>}
                </div>
                <span className={`${s.status} ${completed ? s.statusDone : ''}`}>
                  {statusLabel(task.status)}
                </span>
                {task.chapter_id && (
                  <Link
                    to={`/lesson/${course.goal_id}/${task.chapter_id}`}
                    className={s.rowLink}
                    aria-label={trf('去学这一讲：{0}', [title || chapter])}
                  >
                    {completed ? tr('再看一遍') : tr('去学这一讲')}
                    <ArrowRight size={13} aria-hidden />
                  </Link>
                )}
              </li>
            )
          })}
        </ul>
      </section>
    )
  }

  return (
    <>
      {renderGroup(open, tr('待学 / 进行中'))}
      {renderGroup(done, tr('已完成'))}
      <div className={s.footer}>
        <Button
          variant="primary"
          size="lg"
          iconRight={<ArrowRight size={16} aria-hidden />}
          onClick={onContinue}
        >
          {tr('继续学')}
        </Button>
      </div>
    </>
  )
}

/* ============================================================================
   评估 tab：目标卡 + 验收概况 + 最近评估（最多 3 条）+ 学习报告入口
   ========================================================================== */

function latestEvaluation(list: OutputEvalResult[] | undefined): OutputEvalResult | null {
  if (!list || list.length === 0) return null
  return [...list].sort((a, b) => (b.created_at ?? '').localeCompare(a.created_at ?? ''))[0] ?? null
}

interface EvalQueryLike {
  isPending: boolean
  isError: boolean
  data?: OutputEvalResult[]
}

function EvalTab({
  course, tasks, evalTargets, evalQueries,
}: {
  course: CourseItem
  tasks: GoalTaskItem[]
  evalTargets: GoalTaskItem[]
  evalQueries: ReadonlyArray<EvalQueryLike>
}) {
  const queryClient = useQueryClient()
  const completedCount = tasks.filter(t => t.status === 'completed').length
  const pilotGateCount = tasks.filter(t => t.pilot_gate === true).length
  const health = useQuery({
    queryKey: ['course-health', course.goal_id],
    queryFn: () => getCourseHealth(course.goal_id),
    enabled: Number.isFinite(course.goal_id) && course.goal_id > 0,
    staleTime: 15_000,
    retry: false,
  })
  const refreshCourse = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: qk.courses }),
      queryClient.invalidateQueries({ queryKey: ['goal-tasks', course.goal_id] }),
      queryClient.invalidateQueries({ queryKey: ['course-health', course.goal_id] }),
    ])
  }
  const repair = useMutation({
    mutationFn: () => repairCourseCurriculum(course.goal_id),
    onSuccess: refreshCourse,
  })
  const outcomeGen = useMutation({
    mutationFn: () => generateCourseOutcomes(course.goal_id),
    onSuccess: refreshCourse,
  })
  const data = health.data
  const outcomes = data?.outcomes ?? []

  return (
    <>
      <section className={s.section} aria-label={tr('课程目标')}>
        <h2 className={s.sectionTitle}>{tr('课程目标')}</h2>
        <div className={s.card}>
          <div className={s.goalHead}>
            <span className={s.chip}>
              {course.status === 'completed' ? tr('已完成') : course.status === 'paused' ? tr('已暂停') : tr('进行中')}
            </span>
          </div>
          <dl className={s.metaList}>
            {course.deadline && (
              <div className={s.metaItem}>
                <dt>{tr('截止')}</dt>
                <dd>{course.deadline.slice(0, 10)}</dd>
              </div>
            )}
            <div className={s.metaItem}>
              <dt>{tr('进度')}</dt>
              <dd>{trf('{0}/{1} 章', [course.progress.done, course.progress.total])}</dd>
            </div>
          </dl>
          {health.isPending ? (
            <Skeleton height={64} radius={10} />
          ) : outcomes.length > 0 ? (
            <ol className={s.outcomeList}>
              {outcomes.map((item, index) => (
                <li key={index} className={s.outcomeItem}>
                  <span>{item.text}</span>
                  {item.lesson_ids.length > 0 && (
                    <span className={s.outcomeMeta}>
                      {trf('对应 {0} 个课时', [item.lesson_ids.length])}
                    </span>
                  )}
                </li>
              ))}
            </ol>
          ) : (
            <div className={s.healthActions}>
              <p className={s.evalMuted}>
                {data?.status === 'block'
                  ? tr('先整理课程结构，再生成 3–5 条可检验的课程目标。')
                  : tr('还没有可检验的课程目标（3–5 条）。')}
              </p>
              <Button
                variant="secondary"
                icon={<RefreshCw size={14} aria-hidden />}
                disabled={outcomeGen.isPending || data?.status === 'block'}
                onClick={() => outcomeGen.mutate()}
              >
                {outcomeGen.isPending ? tr('生成中…') : tr('生成课程目标')}
              </Button>
            </div>
          )}
          {outcomeGen.isError && (
            <p className={s.healthError}>
              {outcomeGen.error instanceof Error ? outcomeGen.error.message : tr('课程目标生成失败')}
            </p>
          )}
        </div>
      </section>

      <section className={s.section} aria-label={tr('课程体检')}>
        <h2 className={s.sectionTitle}>{tr('课程体检')}</h2>
        <div className={s.card}>
          {health.isPending ? (
            <Skeleton height={96} radius={12} />
          ) : health.isError ? (
            <div className={s.healthActions}>
              <p className={s.evalMuted}>{tr('体检结果暂时没拿到。')}</p>
              <Button variant="secondary" icon={<RefreshCw size={14} aria-hidden />} onClick={() => void health.refetch()}>
                {tr('重试')}
              </Button>
            </div>
          ) : data && (
            <>
              <div className={s.healthRow}>
                <span className={`${s.healthBadge} ${data.status === 'block' ? s.healthBadgeBlock : data.status === 'warn' ? s.healthBadgeWarn : s.healthBadgeOk}`}>
                  {data.status === 'block' ? tr('需整理') : data.status === 'warn' ? tr('有提醒') : tr('结构合格')}
                </span>
                <span className={s.healthMeta}>
                  {trf('{0} 节 · {1}–{2} 字 · 课时包 {3}/{4}', [
                    data.metrics.top_level_lessons,
                    data.metrics.min_chars,
                    data.metrics.max_chars,
                    data.metrics.pack_ready,
                    data.metrics.top_level_lessons,
                  ])}
                </span>
              </div>
              {data.issues.length > 0 && (
                <ul className={s.healthIssues}>
                  {data.issues.map(issue => (
                    <li key={issue.code} className={issue.severity === 'block' ? s.healthIssueBlock : s.healthIssueWarn}>
                      {issue.message}
                    </li>
                  ))}
                </ul>
              )}
              {data.repairable && (
                <div className={s.healthActions}>
                  <p className={s.evalMuted}>{tr('按原文重切成 3000–6000 字的课时，保留旧章节编号和已有记录。')}</p>
                  <Button
                    variant="primary"
                    icon={<RefreshCw size={14} aria-hidden />}
                    disabled={repair.isPending}
                    onClick={() => repair.mutate()}
                  >
                    {repair.isPending ? tr('整理中…') : tr('整理课程结构')}
                  </Button>
                </div>
              )}
              {repair.isError && (
                <p className={s.healthError}>
                  {repair.error instanceof Error ? repair.error.message : tr('课程结构整理失败')}
                </p>
              )}
              {repair.isSuccess && !repair.isPending && (
                <p className={s.evalMuted}>
                  {repair.data.changed
                    ? trf('已整理为 {0} 节，重新生成课程目标后生效。', [repair.data.lessons?.count ?? data.metrics.top_level_lessons])
                    : tr('课程结构无需整理。')}
                </p>
              )}
            </>
          )}
        </div>
      </section>

      <section className={s.section} aria-label={tr('验收概况')}>
        <h2 className={s.sectionTitle}>{tr('验收概况')}</h2>
        <div className={s.overview}>
          <div className={s.overviewItem}>
            <div className={s.overviewLabel}>{tr('已完成任务')}</div>
            <div className={s.overviewValue}>{completedCount}</div>
          </div>
          <div className={s.overviewItem}>
            <div className={s.overviewLabel}>{tr('试点关卡任务')}</div>
            <div className={s.overviewValue}>{pilotGateCount}</div>
          </div>
        </div>
      </section>

      <section className={s.section} aria-label={tr('最近评估')}>
        <h2 className={s.sectionTitle}>{tr('最近评估')}</h2>
        {evalTargets.length === 0 ? (
          <p className={s.evalMuted}>{tr('还没有评估记录')}</p>
        ) : (
          <div className={s.evalList}>
            {evalTargets.map((task, idx) => {
              const query = evalQueries[idx]
              if (!query || query.isPending) {
                return <Skeleton key={task.id} height={76} radius={14} />
              }
              const latest = query.isError ? null : latestEvaluation(query.data)
              return (
                <div key={task.id} className={s.evalItem}>
                  <div className={s.evalHead}>
                    <span className={s.evalTask}>{task.title}</span>
                    {latest ? (
                      <span className={`${s.evalScore} ${latest.passed ? s.evalPass : s.evalFail}`}>
                        {latest.score} {tr('分')} · {latest.passed ? tr('通过') : tr('未通过')}
                      </span>
                    ) : (
                      <span className={s.evalMuted}>{tr('无评估记录')}</span>
                    )}
                  </div>
                  {latest?.verdict && <p className={s.evalVerdict}>{latest.verdict}</p>}
                  {latest?.created_at && (
                    <time className={s.evalTime} dateTime={latest.created_at}>
                      {formatDateTime(latest.created_at)}
                    </time>
                  )}
                </div>
              )
            })}
          </div>
        )}
      </section>

      <Link to="/eda" className={s.reportLink}>
        <TrendingUp size={15} aria-hidden /> {tr('查看学习报告')} <ArrowRight size={13} aria-hidden />
      </Link>
    </>
  )
}
