import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from 'react'
import { useNavigate } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArrowUpRight,
  BookOpenCheck,
  Check,
  ChevronDown,
  Flame,
  ListTodo,
  NotebookPen,
  PanelRight,
  Plus,
  Route,
  X,
} from 'lucide-react'
import { Skeleton, Tooltip, toast } from '../../ui'
import { useAuthStore } from '../../stores/authStore'
import { qk } from '../queryClient'
import { localDay } from '../../lib/dates'
import { listDailyTasks, updateGoalTask } from '../../services/goalApi'
import { getPlan, savePlan } from '../../services/planApi'
import { clearChatBlockDragState, hasChatBlockDragData, readChatBlockDragData, requestInsertBlockToNotes } from '../../lib/chatBlockDrag'
import { getDueReviewCount } from '../../services/reviewApi'
import { getDailyStats } from '../../services/pomodoroApi'
import { getLearningRoadmap } from '../../services/learningRoadmapApi'
import { ApiRequestError } from '../../services/apiClient'
import { appendTasks, checklistOf, toggleLine } from '../../features/plans/planModel'
import { tr } from '../../i18n'
import { useChrome, useShell } from './shellStore'
import s from './rightRail.module.css'

type RailTool = 'tasks' | 'progress' | 'context'

interface UnifiedTask {
  key: string
  kind: 'goal' | 'plan'
  title: string
  done: boolean
  taskId?: number
  line?: number
  sub?: string | null
}

const TASK_MARKER_RE = /<!--\s*task:(\d+):v\d+\s*-->/

function toolDialogLabel(tool: RailTool): string {
  if (tool === 'tasks') return '今日任务'
  return '学习进度'
}

export function RightUtilityRail({ ready }: { ready: boolean }) {
  const navigate = useNavigate()
  const qc = useQueryClient()
  const user = useAuthStore(st => st.user)
  const chrome = useChrome()
  const asideOpen = useShell(st => st.asideOpen)
  const toggleAside = useShell(st => st.toggleAside)
  const splitNotesOpen = useShell(st => st.splitNotesOpen)
  const setSplitNotesOpen = useShell(st => st.setSplitNotesOpen)

  const [activeTool, setActiveTool] = useState<RailTool | null>(null)
  const railRef = useRef<HTMLElement | null>(null)
  const popoverRef = useRef<HTMLDivElement | null>(null)

  const today = localDay()
  const queryEnabled = Boolean(ready && user?.id)

  // ---------- Tasks state & queries (shared cache keys with TodayPage) ----------
  const [newTaskText, setNewTaskText] = useState('')
  const [savingPlan, setSavingPlan] = useState(false)
  const [pendingTaskKey, setPendingTaskKey] = useState<string | null>(null)
  const [showCompleted, setShowCompleted] = useState(false)

  const dailyTasksQuery = useQuery({
    queryKey: qk.dailyTasks(today),
    queryFn: () => listDailyTasks(today),
    enabled: queryEnabled,
    staleTime: 30_000,
  })
  const todayPlanQuery = useQuery({
    queryKey: ['plans', 'day', today],
    queryFn: () => getPlan(today),
    enabled: queryEnabled,
    staleTime: 30_000,
  })

  const planContent = typeof todayPlanQuery.data?.content === 'string' ? todayPlanQuery.data.content : ''
  const planVersion = typeof todayPlanQuery.data?.version === 'number' ? todayPlanQuery.data.version : 0

  const { pendingTasks, completedTasks, totalTasks } = useMemo(() => {
    const goalTasks = Array.isArray(dailyTasksQuery.data) ? dailyTasksQuery.data : []
    const goalTaskIds = new Set(goalTasks.map(t => t.id))
    const rawLines = planContent.split('\n')
    const planItems = checklistOf(planContent).filter(item => {
      const m = TASK_MARKER_RE.exec(rawLines[item.line] ?? '')
      return !(m && goalTaskIds.has(Number(m[1])))
    })
    const unified: UnifiedTask[] = [
      ...goalTasks.map(task => ({
        key: `goal-${task.id}`,
        kind: 'goal' as const,
        title: task.title,
        done: task.status === 'completed',
        taskId: task.id,
        sub: task.chapter_title ?? null,
      })),
      ...planItems.map(item => ({
        key: `plan-${item.line}`,
        kind: 'plan' as const,
        title: item.title,
        done: item.done,
        line: item.line,
      })),
    ]
    const pending = unified.filter(item => !item.done)
    const completed = unified.filter(item => item.done)
    return { pendingTasks: pending, completedTasks: completed, totalTasks: unified.length }
  }, [dailyTasksQuery.data, planContent])

  const persistPlanUpdate = useCallback(async (buildNext: (current: string) => string) => {
    if (savingPlan) return
    setSavingPlan(true)
    const message = '同步今日任务失败'
    try {
      const saved = await savePlan(today, buildNext(planContent), planVersion)
      qc.setQueryData(['plans', 'day', today], saved)
      void qc.invalidateQueries({ queryKey: ['plans'] })
      void qc.invalidateQueries({ queryKey: qk.dailyTasks(today) })
    } catch (error) {
      if (error instanceof ApiRequestError && error.status === 409) {
        try {
          const fresh = await getPlan(today)
          const saved = await savePlan(today, buildNext(fresh.content), fresh.version ?? 0)
          qc.setQueryData(['plans', 'day', today], saved)
          void qc.invalidateQueries({ queryKey: ['plans'] })
          void qc.invalidateQueries({ queryKey: qk.dailyTasks(today) })
          return
        } catch (retryErr) {
          toast.error(retryErr instanceof Error ? retryErr.message : message)
          return
        }
      }
      toast.error(error instanceof Error ? error.message : message)
    } finally {
      setSavingPlan(false)
    }
  }, [planContent, planVersion, qc, savingPlan, today])

  const handleAddTask = async (e: FormEvent) => {
    e.preventDefault()
    const clean = newTaskText.trim()
    if (!clean || savingPlan) return
    await persistPlanUpdate(current => appendTasks(current, [clean]))
    setNewTaskText('')
  }

  const handleToggleTask = async (item: UnifiedTask) => {
    if (pendingTaskKey) return
    setPendingTaskKey(item.key)
    try {
      if (item.kind === 'goal' && item.taskId != null) {
        await updateGoalTask(item.taskId, { status: item.done ? 'pending' : 'completed' })
        await Promise.all([
          qc.invalidateQueries({ queryKey: qk.dailyTasks(today) }),
          qc.invalidateQueries({ queryKey: qk.dashboard }),
          qc.invalidateQueries({ queryKey: qk.goalContext() }),
          qc.invalidateQueries({ queryKey: ['plans'] }),
        ])
      } else if (item.kind === 'plan' && item.line != null) {
        const targetLine = item.line
        await persistPlanUpdate(current => toggleLine(current, targetLine))
      }
    } catch (error) {
      toast.error(error instanceof Error ? error.message : tr('更新任务失败'))
    } finally {
      setPendingTaskKey(null)
    }
  }

  // ---------- Progress queries (lazy-loaded only when progress panel opens) ----------
  const progressOpen = activeTool === 'progress'
  const roadmapQuery = useQuery({
    queryKey: ['learning-roadmap', 'auto'],
    queryFn: () => getLearningRoadmap('auto'),
    enabled: queryEnabled && progressOpen,
    staleTime: 60_000,
    retry: false,
  })
  const dueReviewQuery = useQuery({
    queryKey: qk.reviewDue,
    queryFn: getDueReviewCount,
    enabled: queryEnabled && progressOpen,
    staleTime: 60_000,
  })
  const pomodoroDailyQuery = useQuery({
    queryKey: qk.pomodoroDaily(7),
    queryFn: () => getDailyStats(7),
    enabled: queryEnabled && progressOpen,
    staleTime: 60_000,
  })

  const roadmapStats = useMemo(() => {
    const roadmap = roadmapQuery.data
    if (!roadmap) return { mastered: 0, total: 0, pct: 0 }
    const allNodes = roadmap.stages.flatMap(stage => stage.nodes)
    const total = roadmap.summary?.required_total > 0 ? roadmap.summary.required_total : allNodes.length
    const mastered = roadmap.summary?.required_total > 0
      ? roadmap.summary.mastered
      : allNodes.filter(node => node.status === 'mastered').length
    const pct = total > 0 ? Math.min(100, Math.max(0, Math.round((mastered / total) * 100))) : 0
    return { mastered, total, pct }
  }, [roadmapQuery.data])

  const todayFocus = useMemo(() => {
    const serverToday = pomodoroDailyQuery.data?.find(day => day.date === today)
    if (serverToday) {
      return {
        minutes: Math.round(serverToday.total_minutes ?? 0),
        sessions: serverToday.completed_count ?? serverToday.count ?? 0,
      }
    }
    return { minutes: 0, sessions: 0 }
  }, [pomodoroDailyQuery.data, today])

  // ---------- Escape dismissal only (cards stay persistently hovering until toggled off) ----------
  useEffect(() => {
    if (!activeTool) return
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        setActiveTool(null)
      }
    }
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [activeTool])

  const handleToggleTool = (tool: RailTool) => {
    setActiveTool(prev => (prev === tool ? null : tool))
  }

  const goAndClose = (path: string) => {
    setActiveTool(null)
    navigate(path)
  }

  const panel = chrome.railPanel
  useEffect(() => {
    setActiveTool(current => current === 'context' ? null : current)
  }, [panel?.id])
  const hasContextTool = Boolean(chrome.railAction || chrome.aside || panel)
  const dueReviewCount = dueReviewQuery.data ?? 0
  const title = '当前学习路线'
  const roadmapTitle = roadmapQuery.data?.goal?.title || roadmapQuery.data?.direction?.title || title
  const asideTitle = chrome.asideLabel ?? tr('上下文面板')

  return (
    <div className={s.railHost} data-nav-background>
      <aside ref={railRef} className={s.rail} aria-label="快捷工具栏">
        {hasContextTool && (
          <>
            <div className={s.cluster}>
              {chrome.railAction ? (
                <Tooltip label={chrome.railAction.label} side="left">
                  <button
                    type="button"
                    className={s.railBtn}
                    aria-label={chrome.railAction.label}
                    aria-pressed={chrome.railAction.active}
                    data-active={chrome.railAction.active || undefined}
                    onClick={() => { setActiveTool(null); chrome.railAction?.onToggle() }}
                  >
                    {chrome.railAction.icon}
                  </button>
                </Tooltip>
              ) : chrome.aside ? (
                <Tooltip label={asideTitle} kbd={['Ctrl', '.']} side="left">
                  <button
                    type="button"
                    className={s.railBtn}
                    aria-label={asideTitle}
                    aria-pressed={asideOpen}
                    data-active={asideOpen || undefined}
                    onClick={toggleAside}
                  >
                    <PanelRight aria-hidden />
                  </button>
                </Tooltip>
              ) : null}
              {panel && (
                <Tooltip label={panel.label} side="left">
                  <button type="button" className={s.railBtn} aria-label={panel.label}
                    aria-expanded={activeTool === 'context'} data-active={activeTool === 'context' || undefined}
                    onClick={() => handleToggleTool('context')}>
                    {panel.icon}
                  </button>
                </Tooltip>
              )}
            </div>
            <span className={s.clusterDivider} aria-hidden />
          </>
        )}

        <div className={s.cluster}>
          <Tooltip label="今日任务" side="left">
            <button
              type="button"
              className={s.railBtn}
              aria-label="今日任务"
              aria-expanded={activeTool === 'tasks'}
              data-active={activeTool === 'tasks' || undefined}
              onClick={() => handleToggleTool('tasks')}
            >
              <ListTodo aria-hidden />
              {pendingTasks.length > 0 && (
                <span className={s.railBadge} aria-hidden>
                  {pendingTasks.length > 9 ? '9+' : pendingTasks.length}
                </span>
              )}
            </button>
          </Tooltip>

          <Tooltip label="分栏笔记" side="left">
            <button
              type="button"
              className={s.railBtn}
              aria-label="分栏笔记"
              data-split-notes-toggle=""
              aria-expanded={splitNotesOpen}
              data-active={splitNotesOpen || undefined}
              onClick={() => {
                setActiveTool(null)
                setSplitNotesOpen(!splitNotesOpen)
              }}
              onDragOver={e => {
                if (!hasChatBlockDragData(e.dataTransfer)) return
                e.preventDefault()
                e.dataTransfer.dropEffect = 'copy'
              }}
              onDrop={e => {
                const block = readChatBlockDragData(e.dataTransfer)
                if (!block) return
                e.preventDefault()
                clearChatBlockDragState()
                setActiveTool(null)
                requestInsertBlockToNotes(block)
              }}
            >
              <NotebookPen aria-hidden />
            </button>
          </Tooltip>

          <Tooltip label="学习进度" side="left">
            <button
              type="button"
              className={s.railBtn}
              aria-label="学习进度"
              aria-expanded={activeTool === 'progress'}
              data-active={activeTool === 'progress' || undefined}
              onClick={() => handleToggleTool('progress')}
            >
              <Route aria-hidden />
            </button>
          </Tooltip>
        </div>
      </aside>

      {activeTool && (activeTool !== 'context' || panel) && (
        <div
          ref={popoverRef}
          className={s.popover}
          role="dialog"
          aria-label={activeTool === 'context' ? panel?.label : toolDialogLabel(activeTool)}
          data-tool={activeTool}
        >
          {activeTool === 'context' && panel?.render(() => setActiveTool(null))}
          {activeTool === 'tasks' && (
            <>
              <header className={s.cardHead}>
                <div className={s.cardHeadLeft}>
                  <h2 className={s.cardTitle}>今日任务</h2>
                  {totalTasks > 0 && (
                    <span className={s.cardMeta}>
                      {`已完成 ${completedTasks.length} / ${totalTasks}`}
                    </span>
                  )}
                </div>
                <div className={s.cardHeadRight}>
                  <button
                    type="button"
                    className={s.editorialLink}
                    onClick={() => goAndClose('/today')}
                  >
                    <span>打开今天</span>
                    <ArrowUpRight aria-hidden />
                  </button>
                  <Tooltip label="收起面板" side="bottom">
                    <button
                      type="button"
                      className={s.miniIconBtn}
                      aria-label="收起面板"
                      onClick={() => setActiveTool(null)}
                    >
                      <X aria-hidden />
                    </button>
                  </Tooltip>
                </div>
              </header>

              <form className={s.quickAddForm} onSubmit={e => void handleAddTask(e)}>
                <input
                  type="text"
                  className={s.fieldInput}
                  value={newTaskText}
                  onChange={e => setNewTaskText(e.target.value)}
                  placeholder="添加今日待办，回车创建…"
                  aria-label="添加今日待办"
                  disabled={savingPlan}
                />
                <button
                  type="submit"
                  className={s.quickAddSubmit}
                  aria-label="创建任务"
                  disabled={!newTaskText.trim() || savingPlan}
                >
                  <Plus aria-hidden />
                </button>
              </form>

              <div className={s.taskScroll}>
                {(dailyTasksQuery.isLoading && todayPlanQuery.isLoading) ? (
                  <div className={s.skeletonStack}>
                    <Skeleton height={18} />
                    <Skeleton height={18} width="82%" />
                    <Skeleton height={18} width="68%" />
                  </div>
                ) : totalTasks === 0 ? (
                  <div className={s.emptyState}>
                    <p className={s.emptyTitle}>今天还没有待办任务</p>
                    <p className={s.emptyHint}>在上方输入并回车即可快速添加</p>
                  </div>
                ) : pendingTasks.length === 0 ? (
                  <div className={s.emptyState}>
                    <p className={s.emptyTitle}>今日待办已全部完成</p>
                  </div>
                ) : (
                  <ul className={s.taskList}>
                    {pendingTasks.map(item => (
                      <li key={item.key}>
                        <button
                          type="button"
                          role="checkbox"
                          aria-checked={false}
                          className={s.taskRow}
                          disabled={pendingTaskKey === item.key || savingPlan}
                          onClick={() => void handleToggleTask(item)}
                        >
                          <span className={s.taskCheck} aria-hidden />
                          <span className={s.taskContent}>
                            <span className={s.taskText}>{item.title}</span>
                            {item.sub && <span className={s.taskSub}>{item.sub}</span>}
                          </span>
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </div>

              {completedTasks.length > 0 && (
                <div className={s.completedSection}>
                  <button
                    type="button"
                    className={s.completedToggle}
                    aria-expanded={showCompleted}
                    onClick={() => setShowCompleted(v => !v)}
                  >
                    <span>{`已完成 (${completedTasks.length})`}</span>
                    <ChevronDown
                      className={s.completedChevron}
                      data-open={showCompleted || undefined}
                      aria-hidden
                    />
                  </button>
                  {showCompleted && (
                    <div className={s.completedListWrap}>
                      <ul className={s.taskList}>
                        {completedTasks.map(item => (
                          <li key={item.key}>
                            <button
                              type="button"
                              role="checkbox"
                              aria-checked={true}
                              className={s.taskRow}
                              disabled={pendingTaskKey === item.key || savingPlan}
                              onClick={() => void handleToggleTask(item)}
                            >
                              <span className={s.taskCheck} data-done="true" aria-hidden>
                                <Check aria-hidden />
                              </span>
                              <span className={s.taskContent}>
                                <span className={s.taskText} data-done="true">{item.title}</span>
                              </span>
                            </button>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              )}
            </>
          )}

          {activeTool === 'progress' && (
            <>
              <header className={s.cardHead}>
                <div className={s.cardHeadLeft}>
                  <h2 className={s.cardTitle}>学习进度</h2>
                </div>
                <div className={s.cardHeadRight}>
                  <button
                    type="button"
                    className={s.editorialLink}
                    onClick={() => goAndClose('/roadmap')}
                  >
                    <span>学习路线</span>
                    <ArrowUpRight aria-hidden />
                  </button>
                  <Tooltip label="收起面板" side="bottom">
                    <button
                      type="button"
                      className={s.miniIconBtn}
                      aria-label="收起面板"
                      onClick={() => setActiveTool(null)}
                    >
                      <X aria-hidden />
                    </button>
                  </Tooltip>
                </div>
              </header>

              <div className={s.kvBody}>
                <button
                  type="button"
                  className={s.roadmapBlock}
                  onClick={() => goAndClose('/roadmap')}
                >
                  {roadmapQuery.isLoading ? (
                    <div className={s.skeletonStack} style={{ padding: 0 }}>
                      <Skeleton height={14} width="65%" />
                      <Skeleton height={6} />
                    </div>
                  ) : roadmapStats.total > 0 ? (
                    <>
                      <div className={s.roadmapTop}>
                        <span className={s.roadmapName} title={roadmapTitle}>{roadmapTitle}</span>
                        <span className={s.roadmapPct}>{`${roadmapStats.pct}%`}</span>
                      </div>
                      <div className={s.progressTrack} aria-hidden>
                        <div className={s.progressFill} style={{ width: `${roadmapStats.pct}%` }} />
                      </div>
                      <span className={s.roadmapSub}>
                        {`已掌握 ${roadmapStats.mastered} / ${roadmapStats.total} 个节点`}
                      </span>
                    </>
                  ) : (
                    <>
                      <div className={s.roadmapTop}>
                        <span className={s.roadmapName}>{roadmapTitle}</span>
                        <ArrowUpRight size={13} aria-hidden />
                      </div>
                      <span className={s.roadmapSub}>暂未生成学习路线</span>
                    </>
                  )}
                </button>

                <div className={s.kvDivider} aria-hidden />

                <button
                  type="button"
                  className={s.kvRow}
                  onClick={() => goAndClose('/pomodoro')}
                >
                  <span className={s.kvKey}>
                    <Flame aria-hidden />
                    <span>今日专注</span>
                  </span>
                  <span className={s.kvValue}>
                    {`${todayFocus.minutes} 分钟 · ${todayFocus.sessions} 个番茄`}
                  </span>
                </button>

                <div className={s.kvDivider} aria-hidden />

                <button
                  type="button"
                  className={s.kvRow}
                  onClick={() => goAndClose('/review')}
                >
                  <span className={s.kvKey}>
                    <BookOpenCheck aria-hidden />
                    <span>到期复习</span>
                  </span>
                  <span className={`${s.kvValue} ${dueReviewCount > 0 ? s.kvValueDue : s.kvValueMuted}`}>
                    {dueReviewCount > 0 ? `${dueReviewCount} 项待复习` : '暂无待复习'}
                  </span>
                </button>
              </div>
            </>
          )}
        </div>
      )}
    </div>
  )
}
