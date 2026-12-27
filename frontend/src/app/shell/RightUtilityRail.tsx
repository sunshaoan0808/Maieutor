import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
} from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArrowUpRight,
  BookOpen,
  BookOpenCheck,
  Check,
  ChevronDown,
  Flame,
  ListTodo,
  MessageSquare,
  NotebookPen,
  PanelRight,
  Plus,
  Route,
  X,
} from 'lucide-react'
import { Skeleton, Spinner, Tooltip, toast } from '../../ui'
import { skipTimedMotion } from '../../ui/motion'
import { useAuthStore } from '../../stores/authStore'
import { qk } from '../queryClient'
import { localDay } from '../../lib/dates'
import { listDailyTasks, updateGoalTask } from '../../services/goalApi'
import { getPlan } from '../../services/planApi'
import { clearChatBlockDragState, hasChatBlockDragData, readChatBlockDragData, requestInsertBlockToNotes } from '../../lib/chatBlockDrag'
import { getDueReviewCount } from '../../services/reviewApi'
import { getDailyStats } from '../../services/pomodoroApi'
import { getLearningRoadmap } from '../../services/learningRoadmapApi'
import { getMasteryMap, type ConceptFact } from '../../services/learningApi'
import { getCurrentStudySession } from '../../services/studySessionApi'
import { checklistOf } from '../../features/plans/planModel'
import { useDayChecklist } from '../../features/plans/useDayChecklist'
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

const TOOL_ORDER: Record<RailTool, number> = { tasks: 0, progress: 1, context: 2 }
const POPOVER_CLOSE_MS = 140

export function RightUtilityRail({ ready }: { ready: boolean }) {
  const navigate = useNavigate()
  const location = useLocation()
  const qc = useQueryClient()
  const user = useAuthStore(st => st.user)
  const chrome = useChrome()
  const asideOpen = useShell(st => st.asideOpen)
  const toggleAside = useShell(st => st.toggleAside)
  const splitNotesOpen = useShell(st => st.splitNotesOpen)
  const setSplitNotesOpen = useShell(st => st.setSplitNotesOpen)

  const [activeTool, setActiveTool] = useState<RailTool | null>(null)
  const [renderedTool, setRenderedTool] = useState<RailTool | null>(null)
  const [closing, setClosing] = useState(false)
  const [switchDir, setSwitchDir] = useState(5)
  const [splitDropOver, setSplitDropOver] = useState(false)
  const [receivedTarget, setReceivedTarget] = useState<'tasks' | 'notes' | 'context' | null>(null)
  const [completedBump, setCompletedBump] = useState(0)
  const railRef = useRef<HTMLElement | null>(null)
  const popoverRef = useRef<HTMLDivElement | null>(null)
  const closeTimerRef = useRef<number | null>(null)
  const receivedTimerRef = useRef<number | null>(null)
  const settleTimersRef = useRef<Map<string, { archive: number; finish: number }>>(new Map())
  const panelId = useId()

  const today = localDay()
  const queryEnabled = Boolean(ready && user?.id)

  // ---------- Tasks state & queries (shared cache keys with TodayPage) ----------
  const [pendingTaskKey, setPendingTaskKey] = useState<string | null>(null)
  const [settlingKeys, setSettlingKeys] = useState<Set<string>>(() => new Set())
  const [archivingKeys, setArchivingKeys] = useState<Set<string>>(() => new Set())
  const [showCompleted, setShowCompleted] = useState(false)

  useEffect(() => {
    if (closeTimerRef.current !== null) {
      window.clearTimeout(closeTimerRef.current)
      closeTimerRef.current = null
    }
    if (activeTool) {
      setRenderedTool(prev => {
        if (prev && prev !== activeTool) {
          setSwitchDir(TOOL_ORDER[activeTool] >= TOOL_ORDER[prev] ? 5 : -5)
        }
        return activeTool
      })
      setClosing(false)
      return
    }
    if (!renderedTool) return
    if (skipTimedMotion()) {
      setRenderedTool(null)
      setClosing(false)
      return
    }
    setClosing(true)
    closeTimerRef.current = window.setTimeout(() => {
      closeTimerRef.current = null
      setRenderedTool(null)
      setClosing(false)
    }, POPOVER_CLOSE_MS)
  }, [activeTool, renderedTool])

  useEffect(() => {
    if (!splitDropOver) return
    const clear = () => setSplitDropOver(false)
    window.addEventListener('dragend', clear)
    window.addEventListener('drop', clear)
    return () => {
      window.removeEventListener('dragend', clear)
      window.removeEventListener('drop', clear)
    }
  }, [splitDropOver])

  useEffect(() => {
    const onCommitted = (event: Event) => {
      const intent = (event as CustomEvent<{ intent?: string }>).detail?.intent ?? ''
      const target: 'tasks' | 'notes' | 'context' =
        intent === 'create_note'
          ? 'notes'
          : intent === 'add_daily_plan_items' || intent === 'create_goal_tasks'
            ? 'tasks'
            : 'context'
      setReceivedTarget(target)
      if (receivedTimerRef.current !== null) window.clearTimeout(receivedTimerRef.current)
      receivedTimerRef.current = window.setTimeout(() => {
        receivedTimerRef.current = null
        setReceivedTarget(null)
      }, 480)
    }
    window.addEventListener('mx:draft-committed', onCommitted)
    return () => {
      window.removeEventListener('mx:draft-committed', onCommitted)
      if (receivedTimerRef.current !== null) window.clearTimeout(receivedTimerRef.current)
    }
  }, [])

  useEffect(() => {
    const timers = settleTimersRef.current
    return () => {
      for (const pair of timers.values()) {
        window.clearTimeout(pair.archive)
        window.clearTimeout(pair.finish)
      }
      timers.clear()
      if (closeTimerRef.current !== null) window.clearTimeout(closeTimerRef.current)
    }
  }, [])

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
  const { planWrite, inputProps, taskInput, composing, addTask, toggleTask } = useDayChecklist(today, planContent, planVersion, todayPlanQuery.isLoading)
  const savingPlan = planWrite !== null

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
    const pending = unified.filter(item => !item.done || settlingKeys.has(item.key))
    const completed = unified.filter(item => item.done && !settlingKeys.has(item.key))
    return { pendingTasks: pending, completedTasks: completed, totalTasks: unified.length }
  }, [dailyTasksQuery.data, planContent, settlingKeys])

  const cancelSettle = useCallback((key: string) => {
    const pair = settleTimersRef.current.get(key)
    if (pair) {
      window.clearTimeout(pair.archive)
      window.clearTimeout(pair.finish)
      settleTimersRef.current.delete(key)
    }
    setSettlingKeys(prev => {
      if (!prev.has(key)) return prev
      const next = new Set(prev)
      next.delete(key)
      return next
    })
    setArchivingKeys(prev => {
      if (!prev.has(key)) return prev
      const next = new Set(prev)
      next.delete(key)
      return next
    })
  }, [])

  const scheduleSettleArchive = useCallback((key: string) => {
    if (skipTimedMotion()) {
      setCompletedBump(n => n + 1)
      return
    }
    cancelSettle(key)
    setSettlingKeys(prev => new Set(prev).add(key))
    const archive = window.setTimeout(() => {
      setArchivingKeys(prev => new Set(prev).add(key))
    }, 520)
    const finish = window.setTimeout(() => {
      settleTimersRef.current.delete(key)
      setSettlingKeys(prev => {
        const next = new Set(prev)
        next.delete(key)
        return next
      })
      setArchivingKeys(prev => {
        const next = new Set(prev)
        next.delete(key)
        return next
      })
      setCompletedBump(n => n + 1)
    }, 760)
    settleTimersRef.current.set(key, { archive, finish })
  }, [cancelSettle])

  const handleToggleTask = async (item: UnifiedTask) => {
    if (pendingTaskKey) return
    const wasSettling = settlingKeys.has(item.key)
    const markingDone = !item.done && !wasSettling
    if (wasSettling) cancelSettle(item.key)
    setPendingTaskKey(item.key)
    try {
      if (item.kind === 'goal' && item.taskId != null) {
        await updateGoalTask(item.taskId, { status: markingDone ? 'completed' : 'pending' })
        if (markingDone) scheduleSettleArchive(item.key)
        await Promise.all([
          qc.invalidateQueries({ queryKey: qk.dailyTasks(today) }),
          qc.invalidateQueries({ queryKey: qk.dashboard }),
          qc.invalidateQueries({ queryKey: qk.goalContext() }),
          qc.invalidateQueries({ queryKey: ['plans'] }),
        ])
      } else if (item.kind === 'plan' && item.line != null) {
        if (markingDone) scheduleSettleArchive(item.key)
        await toggleTask(item.line)
      }
    } catch (error) {
      cancelSettle(item.key)
      toast.error(error instanceof Error ? error.message : tr('更新任务失败'))
    } finally {
      setPendingTaskKey(null)
    }
  }

  // ---------- Progress queries (lazy-loaded only when progress panel opens) ----------
  const progressOpen = activeTool === 'progress'
  const [pickedChapterId, setPickedChapterId] = useState<number | null>(null)
  const roadmapQuery = useQuery({
    queryKey: ['learning-roadmap', 'auto'],
    queryFn: () => getLearningRoadmap('auto'),
    enabled: queryEnabled && progressOpen,
    staleTime: 60_000,
    retry: false,
  })
  const masteryMapQuery = useQuery({
    queryKey: qk.masteryMap,
    queryFn: getMasteryMap,
    enabled: queryEnabled && progressOpen,
    staleTime: 60_000,
    retry: false,
  })
  const studySessionQuery = useQuery({
    queryKey: qk.currentStudySession,
    queryFn: getCurrentStudySession,
    enabled: queryEnabled && progressOpen,
    staleTime: 30_000,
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

  const chapterProgressView = useMemo(() => {
    const materials = masteryMapQuery.data?.materials ?? []
    if (materials.length === 0) return null
    const params = new URLSearchParams(location.search)
    const routeChapterId = Number(params.get('chapter')) || null
    const sessionChapterId = studySessionQuery.data?.task?.chapter_id ?? null

    type FlatChapter = {
      materialId: number
      materialTitle: string
      chapterId: number
      chapterTitle: string
      chapterIndex: number
      observed: number
      total: number
      pct: number
      masteryLevel: number | null
      band: string
      concepts: ConceptFact[]
      siblings: Array<{
        chapterId: number
        chapterTitle: string
        index: number
        observed: number
        total: number
        pct: number
      }>
    }

    const all: FlatChapter[] = []
    for (const mat of materials) {
      const siblingSummaries = mat.chapters.map((ch, idx) => {
        const proj = ch.mastery_projection
        const total = proj?.total_concepts ?? 0
        const observed = proj?.observed_concepts ?? 0
        const pct = total > 0
          ? Math.min(100, Math.max(0, Math.round((observed / total) * 100)))
          : ch.mastery_level != null
            ? Math.min(100, Math.max(0, Math.round(ch.mastery_level)))
            : 0
        return { chapterId: ch.chapter_id, chapterTitle: ch.chapter_title, index: idx + 1, observed, total, pct }
      })
      mat.chapters.forEach((ch, idx) => {
        const summary = siblingSummaries[idx]
        all.push({
          materialId: mat.material_id,
          materialTitle: mat.material_title,
          chapterId: ch.chapter_id,
          chapterTitle: ch.chapter_title,
          chapterIndex: idx + 1,
          observed: summary.observed,
          total: summary.total,
          pct: summary.pct,
          masteryLevel: ch.mastery_level,
          band: ch.band,
          concepts: ch.mastery_projection?.concepts ?? [],
          siblings: siblingSummaries,
        })
      })
    }
    if (all.length === 0) return null
    const byId = (id: number | null) => (id ? all.find(c => c.chapterId === id) ?? null : null)
    const chosen =
      byId(pickedChapterId)
      ?? byId(routeChapterId)
      ?? byId(sessionChapterId)
      ?? all.find(c => c.total > 0 && c.observed > 0 && c.observed < c.total)
      ?? all.find(c => c.total > 0 && c.observed > 0)
      ?? all.find(c => c.total > 0)
      ?? all[0]
    return chosen
  }, [location.search, masteryMapQuery.data, pickedChapterId, studySessionQuery.data])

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

  const dismissPanel = useCallback((options?: { restoreFocus?: boolean }) => {
    const restoreFocus = options?.restoreFocus ?? true
    if (restoreFocus && popoverRef.current?.contains(document.activeElement)) {
      railRef.current?.querySelector<HTMLButtonElement>('[aria-controls]')?.focus({ preventScroll: true })
    }
    setActiveTool(null)
  }, [])

  const closePanel = useCallback(() => {
    dismissPanel()
  }, [dismissPanel])

  useLayoutEffect(() => {
    const pane = popoverRef.current
    if (!pane || !activeTool) return
    const trigger = railRef.current?.querySelector<HTMLButtonElement>('[aria-controls]')
    if (trigger) {
      const box = trigger.getBoundingClientRect()
      const paneRect = pane.getBoundingClientRect()
      pane.style.setProperty('--rail-origin', `${Math.round(box.top + box.height / 2 - paneRect.top)}px`)
    }
    if (activeTool === 'tasks') taskInput.current?.focus({ preventScroll: true })
    else if (trigger?.matches(':focus-visible')) {
      pane.querySelector<HTMLElement>('[aria-checked="true"], button:not([aria-label])')?.focus({ preventScroll: true })
    }
  }, [activeTool, taskInput])

  // Escape only dismisses the topmost interaction, never an IME candidate list.
  useEffect(() => {
    if (!activeTool) return
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.isComposing || composing.current) return
      // Radix also dismisses the trigger tooltip on Escape. Don't require a
      // second press when focus is already in our panel; respect nested portals.
      if (event.defaultPrevented && !popoverRef.current?.contains(event.target as Node)) return
      event.preventDefault()
      dismissPanel()
    }
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [activeTool, composing, dismissPanel])

  // Auto-collapse the floating drawer on outside pointerdown without blocking
  // the user's target interaction or stealing focus back to the rail trigger.
  useEffect(() => {
    if (!activeTool) return
    const onPointerDown = (event: PointerEvent) => {
      if (composing.current) return
      const target = event.target
      if (!(target instanceof Node)) return
      if (popoverRef.current?.contains(target) || railRef.current?.contains(target)) return
      const targetEl = target instanceof Element ? target : target.parentElement
      if (
        targetEl?.closest(
          '[data-radix-popper-content-wrapper], [role="menu"], [role="listbox"], [role="alertdialog"], [data-mx-keep-rail-open]',
        )
      ) {
        return
      }
      dismissPanel({ restoreFocus: false })
    }
    document.addEventListener('pointerdown', onPointerDown, true)
    return () => {
      document.removeEventListener('pointerdown', onPointerDown, true)
    }
  }, [activeTool, composing, dismissPanel])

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
  const displayedTool = activeTool ?? renderedTool

  return (
    <div className={s.railHost} data-nav-background>
      <aside ref={railRef} className={s.rail} aria-label="快捷工具栏" onKeyDown={event => {
        if (event.altKey || event.metaKey || event.ctrlKey) return
        const buttons = Array.from(event.currentTarget.querySelectorAll<HTMLButtonElement>('button:not(:disabled)'))
        const i = buttons.indexOf(event.target as HTMLButtonElement)
        if (i < 0) return
        const next = event.key === 'Home' ? 0 : event.key === 'End' ? buttons.length - 1
          : event.key === 'ArrowDown' ? (i + 1) % buttons.length
          : event.key === 'ArrowUp' ? (i + buttons.length - 1) % buttons.length : null
        if (next === null) return
        event.preventDefault()
        buttons[next].focus({ preventScroll: true })
      }}>
        <div className={s.cluster}>
          <Tooltip label="今日任务" side="left">
            <button
              type="button"
              className={s.railBtn}
              aria-label="今日任务"
              data-rail-tool="tasks"
              data-received={receivedTarget === 'tasks' || undefined}
              aria-controls={activeTool === 'tasks' ? panelId : undefined}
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
              data-drop-over={splitDropOver ? 'true' : undefined}
              data-received={receivedTarget === 'notes' || undefined}
              aria-expanded={splitNotesOpen}
              data-active={splitNotesOpen || undefined}
              onClick={() => {
                setActiveTool(null)
                setSplitNotesOpen(!splitNotesOpen)
              }}
              onDragEnter={e => {
                if (!hasChatBlockDragData(e.dataTransfer)) return
                setSplitDropOver(true)
              }}
              onDragOver={e => {
                if (!hasChatBlockDragData(e.dataTransfer)) return
                e.preventDefault()
                e.dataTransfer.dropEffect = 'copy'
                if (!splitDropOver) setSplitDropOver(true)
              }}
              onDragLeave={e => {
                if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
                  setSplitDropOver(false)
                }
              }}
              onDrop={e => {
                setSplitDropOver(false)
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
              data-rail-tool="progress"
              aria-controls={activeTool === 'progress' ? panelId : undefined}
              aria-expanded={activeTool === 'progress'}
              data-active={activeTool === 'progress' || undefined}
              onClick={() => handleToggleTool('progress')}
            >
              <Route aria-hidden />
            </button>
          </Tooltip>
        </div>

        {hasContextTool && (
          <>
            <span className={s.clusterDivider} aria-hidden />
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
                  <button
                    type="button"
                    className={s.railBtn}
                    aria-label={panel.label}
                    data-rail-panel={panel.id}
                    data-received={receivedTarget === 'context' || undefined}
                    aria-controls={activeTool === 'context' ? panelId : undefined}
                    aria-expanded={activeTool === 'context'}
                    data-active={activeTool === 'context' || undefined}
                    onClick={() => handleToggleTool('context')}
                  >
                    {panel.icon}
                    {typeof panel.badge === 'number' && panel.badge > 0 && (
                      <span className={s.railBadge} aria-hidden>
                        {panel.badge > 9 ? '9+' : panel.badge}
                      </span>
                    )}
                  </button>
                </Tooltip>
              )}
            </div>
          </>
        )}
      </aside>

      {displayedTool && (displayedTool !== 'context' || panel) && (
        <div
          id={panelId}
          ref={popoverRef}
          className={s.popover}
          role="dialog"
          aria-label={displayedTool === 'context' ? panel?.label : toolDialogLabel(displayedTool)}
          data-tool={displayedTool}
          data-closing={closing || undefined}
        >
          <div
            key={displayedTool}
            className={s.toolBody}
            style={{ '--switch-dir': `${switchDir}px` } as CSSProperties}
          >
          {displayedTool === 'context' && panel?.render(closePanel)}
          {displayedTool === 'tasks' && (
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
                      onClick={closePanel}
                    >
                      <X aria-hidden />
                    </button>
                  </Tooltip>
                </div>
              </header>

              <form className={s.quickAddForm} onSubmit={addTask}>
                <input
                  {...inputProps}
                  type="text"
                  className={s.fieldInput}
                  placeholder="添加今日待办，回车创建…"
                  aria-label="添加今日待办"
                />
                <button
                  type="submit"
                  className={s.quickAddSubmit}
                  aria-label="创建任务"
                  disabled={!inputProps.value.trim() || savingPlan || todayPlanQuery.isLoading}
                  aria-busy={planWrite === 'add'}
                >
                  {planWrite === 'add' ? <Spinner size={14} /> : <Plus aria-hidden />}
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
                    {pendingTasks.map(item => {
                      const isJustChecked = settlingKeys.has(item.key)
                      const isArchiving = archivingKeys.has(item.key)
                      return (
                        <li
                          key={item.key}
                          className={s.taskRowCollapse}
                          data-archiving={isArchiving || undefined}
                        >
                          <div>
                            <button
                              type="button"
                              role="checkbox"
                              aria-checked={isJustChecked}
                              className={s.taskRow}
                              aria-busy={pendingTaskKey === item.key}
                              disabled={pendingTaskKey !== null || savingPlan}
                              onClick={() => void handleToggleTask(item)}
                            >
                              <span
                                className={s.taskCheck}
                                data-done={isJustChecked || undefined}
                                data-just-checked={isJustChecked || undefined}
                                aria-hidden
                              >
                                {pendingTaskKey === item.key ? <Spinner /> : <Check />}
                              </span>
                              <span className={s.taskContent}>
                                <span className={s.taskText} data-done={isJustChecked || undefined}>
                                  {item.title}
                                </span>
                                {item.sub && <span className={s.taskSub}>{item.sub}</span>}
                              </span>
                            </button>
                          </div>
                        </li>
                      )
                    })}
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
                    <span key={completedBump} className={completedBump > 0 ? s.completedCountBump : undefined}>
                      {`已完成 (${completedTasks.length})`}
                    </span>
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
                              aria-busy={pendingTaskKey === item.key}
                              disabled={pendingTaskKey !== null || savingPlan}
                              onClick={() => void handleToggleTask(item)}
                            >
                              <span className={s.taskCheck} data-done="true" aria-hidden>
                                {pendingTaskKey === item.key ? <Spinner /> : <Check aria-hidden />}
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

          {displayedTool === 'progress' && (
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
                      onClick={closePanel}
                    >
                      <X aria-hidden />
                    </button>
                  </Tooltip>
                </div>
              </header>

              <div className={s.kvBody}>
                {/* Chapter-level status card: concrete per-chapter progress & concept checklist */}
                {masteryMapQuery.isLoading ? (
                  <div className={s.chapterCard}>
                    <Skeleton height={12} width="42%" />
                    <Skeleton height={15} width="72%" />
                    <Skeleton height={6} />
                  </div>
                ) : chapterProgressView ? (
                  <section className={s.chapterCard} aria-label={tr('本章学习进度')}>
                    <div className={s.chapterKickerRow}>
                      <span className={s.chapterBook} title={chapterProgressView.materialTitle}>
                        <BookOpen size={12} aria-hidden />
                        <span>{chapterProgressView.materialTitle}</span>
                      </span>
                      <span
                        className={s.chapterTonePill}
                        data-tone={
                          chapterProgressView.total > 0 && chapterProgressView.observed >= chapterProgressView.total
                            ? 'done'
                            : chapterProgressView.observed > 0
                              ? 'active'
                              : 'idle'
                        }
                      >
                        {chapterProgressView.total > 0 && chapterProgressView.observed >= chapterProgressView.total
                          ? tr('本章已覆')
                          : chapterProgressView.observed > 0
                            ? tr('学习中')
                            : tr('待开始')}
                      </span>
                    </div>

                    <div className={s.chapterTitleRow}>
                      <strong className={s.chapterTitle} title={chapterProgressView.chapterTitle}>
                        {chapterProgressView.chapterTitle}
                      </strong>
                      <span className={s.chapterPct}>{`${chapterProgressView.pct}%`}</span>
                    </div>

                    <div className={s.progressTrack} aria-hidden>
                      <div
                        className={s.chapterProgressFill}
                        style={{ width: `${Math.max(chapterProgressView.pct, chapterProgressView.observed > 0 ? 6 : 0)}%` }}
                      />
                    </div>

                    <span className={s.chapterSub}>
                      {chapterProgressView.total > 0
                        ? `已练 ${chapterProgressView.observed} / ${chapterProgressView.total} 个核心知识点`
                        : tr('本章知识点待梳理，提问或精读后自动点亮')}
                    </span>

                    {chapterProgressView.concepts.length > 0 && (
                      <div className={s.chapterConcepts} role="list" aria-label={tr('本章知识点清单')}>
                        {chapterProgressView.concepts.slice(0, 8).map(c => {
                          const state = c.attention
                            ? 'attention'
                            : c.ways.length >= 2
                              ? 'solid'
                              : c.ways.length === 1
                                ? 'seen'
                                : 'todo'
                          return (
                            <span
                              key={c.id}
                              role="listitem"
                              className={s.conceptChip}
                              data-state={state}
                              title={
                                c.attention === 'missed'
                                  ? `${c.name} · 上次有卡点，建议巩固`
                                  : c.attention === 'due'
                                    ? `${c.name} · 该复习了`
                                    : c.ways.length > 0
                                      ? `${c.name} · 已练 ${c.ways.length} 种方式`
                                      : `${c.name} · 尚未开始`
                              }
                            >
                              <i className={s.conceptDot} aria-hidden />
                              <span>{c.name}</span>
                            </span>
                          )
                        })}
                        {chapterProgressView.concepts.length > 8 && (
                          <span className={s.conceptOverflow}>
                            +{chapterProgressView.concepts.length - 8}
                          </span>
                        )}
                      </div>
                    )}

                    {chapterProgressView.siblings.length > 1 && (
                      <div className={s.chapterSwitcher} role="tablist" aria-label={tr('切换本章状态卡')}>
                        {chapterProgressView.siblings.map(sib => (
                          <button
                            key={sib.chapterId}
                            type="button"
                            role="tab"
                            aria-selected={sib.chapterId === chapterProgressView.chapterId}
                            className={s.chapterPill}
                            data-done={sib.total > 0 && sib.observed >= sib.total ? 'true' : undefined}
                            title={`${sib.chapterTitle} (${sib.pct}%)`}
                            onClick={() => setPickedChapterId(sib.chapterId)}
                          >
                            {`第${sib.index}章`}
                          </button>
                        ))}
                      </div>
                    )}

                    <div className={s.chapterActions}>
                      <button
                        type="button"
                        className={s.chapterActionBtn}
                        onClick={() => goAndClose(`/materials?id=${chapterProgressView.materialId}&chapter=${chapterProgressView.chapterId}`)}
                      >
                        <BookOpen size={12} aria-hidden />
                        <span>{tr('阅读本章')}</span>
                      </button>
                      <button
                        type="button"
                        className={s.chapterActionBtn}
                        onClick={() => goAndClose(`/?material=${chapterProgressView.materialId}&chapter=${chapterProgressView.chapterId}`)}
                      >
                        <MessageSquare size={12} aria-hidden />
                        <span>{tr('本章问教练')}</span>
                      </button>
                    </div>
                  </section>
                ) : null}

                {chapterProgressView && <div className={s.kvDivider} aria-hidden />}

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
        </div>
      )}
    </div>
  )
}
