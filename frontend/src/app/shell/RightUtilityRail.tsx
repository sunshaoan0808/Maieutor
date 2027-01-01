import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent as ReactKeyboardEvent,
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
  Pause,
  Pin,
  PinOff,
  Play,
  Plus,
  RotateCcw,
  Route,
  Timer,
  X,
} from 'lucide-react'
import { Button, Skeleton, Tooltip } from '../../ui/controls'
import { toast } from '../../ui/toast'
import { useAuthStore } from '../../stores/authStore'
import { usePomodoroStore } from '../../stores/pomodoroStore'
import { qk } from '../queryClient'
import { localDay } from '../../lib/dates'
import { listDailyTasks, updateGoalTask } from '../../services/goalApi'
import { getPlan, savePlan } from '../../services/planApi'
import { createMaterial } from '../../services/materialApi'
import { getDueReviewCount } from '../../services/reviewApi'
import { getDailyStats } from '../../services/pomodoroApi'
import { getLearningRoadmap } from '../../services/learningRoadmapApi'
import { ApiRequestError } from '../../services/apiClient'
import { skipTimedMotion } from '../../ui/motion'
import { appendTasks, checklistOf, toggleLine } from '../../features/plans/planModel'
import { tr } from '../../i18n'
import { useChrome, useRightRailObstruction, useShell } from './shellStore'
import s from './rightRail.module.css'

type RailTool = 'tasks' | 'notes' | 'progress' | 'pomodoro'

interface QuickNoteDraft {
  title: string
  content: string
}

interface UnifiedTask {
  key: string
  kind: 'goal' | 'plan'
  title: string
  done: boolean
  taskId?: number
  line?: number
  sub?: string | null
}

const QUICK_NOTE_STORAGE_KEY = 'mx_rail_quick_note'
const TASK_MARKER_RE = /<!--\s*task:(\d+):v\d+\s*-->/
const POMO_PRESETS = [15, 25, 45] as const
const RING_RADIUS = 14.25
const RING_CIRCUMFERENCE = 2 * Math.PI * RING_RADIUS

function readQuickNoteDraft(): QuickNoteDraft {
  try {
    const raw = localStorage.getItem(QUICK_NOTE_STORAGE_KEY)
    if (!raw) return { title: '', content: '' }
    const parsed = JSON.parse(raw) as Partial<QuickNoteDraft> | null
    return {
      title: typeof parsed?.title === 'string' ? parsed.title : '',
      content: typeof parsed?.content === 'string' ? parsed.content : '',
    }
  } catch {
    return { title: '', content: '' }
  }
}

function writeQuickNoteDraft(draft: QuickNoteDraft): void {
  try {
    if (!draft.title.trim() && !draft.content.trim()) {
      localStorage.removeItem(QUICK_NOTE_STORAGE_KEY)
    } else {
      localStorage.setItem(QUICK_NOTE_STORAGE_KEY, JSON.stringify(draft))
    }
  } catch {
    // Ignore storage unavailability in private browsing contexts.
  }
}

function formatClock(seconds: number): string {
  const safe = Math.max(0, Math.floor(seconds))
  const m = Math.floor(safe / 60)
  const sec = safe % 60
  return `${String(m).padStart(2, '0')}:${String(sec).padStart(2, '0')}`
}

function deriveQuickNoteTitle(title: string, content: string, today: string): string {
  const cleanTitle = title.trim()
  if (cleanTitle) return cleanTitle
  const firstLine = content
    .split('\n')
    .map(line => line.replace(/^#+\s*/, '').trim())
    .find(Boolean)
  if (firstLine) return firstLine.slice(0, 48)
  return `随手笔记 ${today}`
}

function toolDialogLabel(tool: RailTool): string {
  if (tool === 'tasks') return '今日任务'
  if (tool === 'notes') return '随手笔记'
  if (tool === 'progress') return '学习进度'
  return '番茄钟'
}

function pomoStatusLabel(isPaused: boolean, timerMode: string): string {
  if (isPaused) return '已暂停'
  if (timerMode === 'break') return '休息中'
  return '专注中'
}

export function RightUtilityRail({ ready }: { ready: boolean }) {
  const navigate = useNavigate()
  const qc = useQueryClient()
  const user = useAuthStore(st => st.user)
  const chrome = useChrome()
  const asideOpen = useShell(st => st.asideOpen)
  const toggleAside = useShell(st => st.toggleAside)
  const quickNotePinned = useShell(st => st.quickNotePinned)
  const setQuickNotePinned = useShell(st => st.setQuickNotePinned)

  useRightRailObstruction(quickNotePinned)

  const [activeTool, setActiveTool] = useState<RailTool | null>(null)
  const [renderedTool, setRenderedTool] = useState<RailTool | null>(null)
  const [closing, setClosing] = useState(false)
  const railRef = useRef<HTMLElement | null>(null)
  const popoverRef = useRef<HTMLDivElement | null>(null)
  const closeTimerRef = useRef<number | null>(null)
  const taskInputRef = useRef<HTMLInputElement | null>(null)
  const composing = useRef(false)
  const panelId = useId()

  useEffect(() => {
    if (closeTimerRef.current !== null) {
      window.clearTimeout(closeTimerRef.current)
      closeTimerRef.current = null
    }
    if (activeTool) {
      setRenderedTool(activeTool)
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
    }, 140)
  }, [activeTool, renderedTool])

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

  // ---------- Quick Note state & persistence ----------
  const [noteDraft, setNoteDraft] = useState<QuickNoteDraft>(readQuickNoteDraft)
  const [savingNote, setSavingNote] = useState(false)
  const hasNoteDraft = Boolean(noteDraft.title.trim() || noteDraft.content.trim())

  const updateNoteDraft = useCallback((patch: Partial<QuickNoteDraft>) => {
    setNoteDraft(prev => {
      const next = { ...prev, ...patch }
      writeQuickNoteDraft(next)
      return next
    })
  }, [])

  const handleSaveQuickNote = async () => {
    if (savingNote || !hasNoteDraft) return
    setSavingNote(true)
    try {
      const title = deriveQuickNoteTitle(noteDraft.title, noteDraft.content, today)
      const saved = await createMaterial({
        title,
        content: noteDraft.content.trim(),
        file_type: 'md',
      })
      void qc.invalidateQueries({ queryKey: qk.materials })
      const empty = { title: '', content: '' }
      setNoteDraft(empty)
      writeQuickNoteDraft(empty)
      toast.success('已保存到资料库', {
        description: saved.title,
        actions: [
          {
            label: '打开资料',
            onClick: () => navigate(`/materials?id=${saved.id}`),
            variant: 'secondary',
          },
        ],
      })
    } catch (error) {
      const message = '保存笔记失败'
      toast.error(error instanceof Error ? error.message : message)
    } finally {
      setSavingNote(false)
    }
  }

  const handleNoteKeyDown = (e: ReactKeyboardEvent<HTMLTextAreaElement>) => {
    if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
      e.preventDefault()
      void handleSaveQuickNote()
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

  // ---------- Pomodoro live store ----------
  const isRunning = usePomodoroStore(st => st.isRunning)
  const isPaused = usePomodoroStore(st => st.isPaused)
  const remainingTime = usePomodoroStore(st => st.remainingTime)
  const currentTask = usePomodoroStore(st => st.currentTask)
  const duration = usePomodoroStore(st => st.duration)
  const focusDuration = usePomodoroStore(st => st.focusDuration)
  const timerMode = usePomodoroStore(st => st.timerMode)
  const needsOvertimeConfirm = usePomodoroStore(st => st.needsOvertimeConfirm)
  const pomodoroRecords = usePomodoroStore(st => st.records)
  const startTimer = usePomodoroStore(st => st.startTimer)
  const startBreakTimer = usePomodoroStore(st => st.startBreakTimer)
  const pauseTimer = usePomodoroStore(st => st.pauseTimer)
  const resumeTimer = usePomodoroStore(st => st.resumeTimer)
  const resetTimer = usePomodoroStore(st => st.resetTimer)
  const resolveOvertime = usePomodoroStore(st => st.resolveOvertime)

  const [pomoTaskInput, setPomoTaskInput] = useState('')
  const [presetMinutes, setPresetMinutes] = useState<number>(() => (
    POMO_PRESETS.includes(focusDuration as 15 | 25 | 45) ? focusDuration : 25
  ))

  const pomoActive = isRunning || isPaused
  const pomoTotalSeconds = Math.max(1, duration * 60)
  const pomoElapsedRatio = Math.max(0.03, Math.min(1, 1 - remainingTime / pomoTotalSeconds))
  const pomoDashOffset = RING_CIRCUMFERENCE * (1 - pomoElapsedRatio)

  const todayFocus = useMemo(() => {
    const serverToday = pomodoroDailyQuery.data?.find(day => day.date === today)
    if (serverToday) {
      return {
        minutes: Math.round(serverToday.total_minutes ?? 0),
        sessions: serverToday.completed_count ?? serverToday.count ?? 0,
      }
    }
    const todayRecs = pomodoroRecords.filter(r => r.date === today)
    const minutes = todayRecs.reduce((sum, r) => sum + (r.duration || 0), 0)
    const sessions = todayRecs.filter(r => r.completed !== false).length
    return { minutes, sessions }
  }, [pomodoroDailyQuery.data, pomodoroRecords, today])

  // ---------- Outside click, Escape & focus management for floating popovers ----------
  const dismissPanel = useCallback((options?: { restoreFocus?: boolean }) => {
    const restoreFocus = options?.restoreFocus ?? true
    if (restoreFocus && popoverRef.current?.contains(document.activeElement)) {
      const triggers = railRef.current
        ? Array.from(railRef.current.querySelectorAll<HTMLButtonElement>('[aria-controls]'))
        : []
      const trigger = triggers.find(el => el.getAttribute('aria-controls') === panelId) ?? triggers[0]
      trigger?.focus({ preventScroll: true })
    }
    setActiveTool(null)
  }, [])

  const closePanel = useCallback(() => dismissPanel(), [dismissPanel])

  useLayoutEffect(() => {
    if (!activeTool) return
    const pane = popoverRef.current
    if (!pane) return
    const triggers = railRef.current
      ? Array.from(railRef.current.querySelectorAll<HTMLButtonElement>('[aria-controls]'))
      : []
    const trigger = triggers.find(el => el.getAttribute('aria-controls') === panelId) ?? triggers[0]
    if (trigger) {
      const box = trigger.getBoundingClientRect()
      const paneRect = pane.getBoundingClientRect()
      pane.style.setProperty('--rail-origin', `${Math.round(box.top + box.height / 2 - paneRect.top)}px`)
      if (activeTool === 'tasks') {
        taskInputRef.current?.focus({ preventScroll: true })
      } else if (trigger.matches(':focus-visible')) {
        pane.querySelector<HTMLElement>('[aria-checked="true"], button:not([aria-label])')?.focus({ preventScroll: true })
      }
    }
  }, [activeTool, panelId])

  // Escape only dismisses the topmost interaction, never an IME candidate list.
  useEffect(() => {
    if (!activeTool) return
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.isComposing || composing.current) return
      if (event.defaultPrevented && !popoverRef.current?.contains(event.target as Node)) return
      event.preventDefault()
      dismissPanel()
    }
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [activeTool, dismissPanel])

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
  }, [activeTool, dismissPanel])

  const handleToggleTool = (tool: RailTool) => {
    if (tool === 'notes' && quickNotePinned) {
      setQuickNotePinned(false)
      setActiveTool(null)
      return
    }
    setActiveTool(prev => (prev === tool ? null : tool))
  }

  const goAndClose = (path: string) => {
    setActiveTool(null)
    navigate(path)
  }

  const hasContextTool = Boolean(chrome.railAction || chrome.aside)
  const dueReviewCount = dueReviewQuery.data ?? 0
  const title = '当前学习路线'
  const roadmapTitle = roadmapQuery.data?.goal?.title || roadmapQuery.data?.direction?.title || title
  const asideTitle = chrome.asideLabel ?? tr('上下文面板')
  const displayedTool = activeTool ?? renderedTool

  const renderQuickNoteInner = (pinned: boolean) => (
    <>
      <header className={s.cardHead}>
        <div className={s.cardHeadLeft}>
          <h2 className={s.cardTitle}>随手笔记</h2>
        </div>
        <div className={s.cardHeadRight}>
          <Tooltip label={pinned ? '取消固定' : '固定为侧栏'} side="bottom">
            <button
              type="button"
              className={s.miniIconBtn}
              aria-label={pinned ? '取消固定' : '固定为侧栏'}
              aria-pressed={pinned}
              data-active={pinned || undefined}
              onClick={() => {
                if (pinned) {
                  setQuickNotePinned(false)
                  setActiveTool('notes')
                } else {
                  setQuickNotePinned(true)
                  setActiveTool(null)
                }
              }}
            >
              {pinned ? <PinOff aria-hidden /> : <Pin aria-hidden />}
            </button>
          </Tooltip>
          <Tooltip label="关闭随手笔记" side="bottom">
            <button
              type="button"
              className={s.miniIconBtn}
              aria-label="关闭随手笔记"
              onClick={() => {
                if (pinned) setQuickNotePinned(false)
                setActiveTool(null)
              }}
            >
              <X aria-hidden />
            </button>
          </Tooltip>
        </div>
      </header>

      <div className={s.noteBody}>
        <input
          type="text"
          className={s.noteTitleInput}
          value={noteDraft.title}
          onChange={e => updateNoteDraft({ title: e.target.value })}
          placeholder="笔记标题（可选）"
          aria-label="笔记标题（可选）"
        />
        <textarea
          className={s.noteTextarea}
          value={noteDraft.content}
          onChange={e => updateNoteDraft({ content: e.target.value })}
          onKeyDown={handleNoteKeyDown}
          placeholder="随时记录想法、摘录或知识点…"
          aria-label="随手笔记内容"
        />
      </div>

      <footer className={s.noteFoot}>
        <button
          type="button"
          className={s.editorialLink}
          onClick={() => goAndClose('/materials')}
        >
          <span>打开资料库</span>
          <ArrowUpRight aria-hidden />
        </button>
        <Button
          variant="primary"
          size="sm"
          loading={savingNote}
          disabled={!hasNoteDraft}
          onClick={() => void handleSaveQuickNote()}
        >
          保存到资料库
        </Button>
      </footer>
    </>
  )

  return (
    <div className={s.railHost} data-nav-background>
      {quickNotePinned && (
        <section
          className={s.dockedNote}
          aria-label="随手笔记"
          data-testid="rail-docked-note"
        >
          {renderQuickNoteInner(true)}
        </section>
      )}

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
                    onClick={chrome.railAction.onToggle}
                  >
                    {chrome.railAction.icon}
                  </button>
                </Tooltip>
              ) : (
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
              aria-controls={panelId}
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

          <Tooltip label="随手笔记" side="left">
            <button
              type="button"
              className={s.railBtn}
              aria-label="随手笔记"
              aria-controls={panelId}
              aria-expanded={activeTool === 'notes' || quickNotePinned}
              data-active={activeTool === 'notes' || quickNotePinned || undefined}
              onClick={() => handleToggleTool('notes')}
            >
              <NotebookPen aria-hidden />
              {hasNoteDraft && !quickNotePinned && activeTool !== 'notes' && (
                <span className={s.railDraftDot} aria-hidden />
              )}
            </button>
          </Tooltip>

          <Tooltip label="学习进度" side="left">
            <button
              type="button"
              className={s.railBtn}
              aria-label="学习进度"
              aria-controls={panelId}
              aria-expanded={activeTool === 'progress'}
              data-active={activeTool === 'progress' || undefined}
              onClick={() => handleToggleTool('progress')}
            >
              <Route aria-hidden />
            </button>
          </Tooltip>

          <Tooltip label="番茄钟" side="left">
            <button
              type="button"
              className={s.railBtn}
              aria-label="番茄钟"
              aria-controls={panelId}
              aria-expanded={activeTool === 'pomodoro'}
              data-active={activeTool === 'pomodoro' || undefined}
              data-running={isRunning || undefined}
              data-mode={timerMode}
              onClick={() => handleToggleTool('pomodoro')}
            >
              {pomoActive && (
                <svg
                  viewBox="0 0 32 32"
                  className={s.pomoRingSvg}
                  data-mode={timerMode}
                  data-paused={isPaused || undefined}
                  aria-hidden
                >
                  <circle cx="16" cy="16" r={RING_RADIUS} className={s.pomoRingTrack} />
                  <circle
                    cx="16"
                    cy="16"
                    r={RING_RADIUS}
                    className={s.pomoRingArc}
                    strokeDasharray={RING_CIRCUMFERENCE}
                    strokeDashoffset={pomoDashOffset}
                  />
                </svg>
              )}
              <Timer aria-hidden />
            </button>
          </Tooltip>
        </div>
      </aside>

      {displayedTool && !(displayedTool === 'notes' && quickNotePinned) && (
        <div
          ref={popoverRef}
          id={panelId}
          className={s.popover}
          role="dialog"
          aria-label={toolDialogLabel(displayedTool)}
          data-tool={displayedTool}
          data-closing={closing || undefined}
          data-shifted={quickNotePinned || undefined}
          onCompositionStart={() => { composing.current = true }}
          onCompositionEnd={() => { composing.current = false }}
        >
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

              <form className={s.quickAddForm} onSubmit={e => void handleAddTask(e)}>
                <input
                  ref={taskInputRef}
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

          {displayedTool === 'notes' && !quickNotePinned && renderQuickNoteInner(false)}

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

          {displayedTool === 'pomodoro' && (
            <>
              <header className={s.cardHead}>
                <div className={s.cardHeadLeft}>
                  <h2 className={s.cardTitle}>番茄钟</h2>
                  {pomoActive && (
                    <span className={s.cardMeta}>
                      {pomoStatusLabel(isPaused, timerMode)}
                    </span>
                  )}
                </div>
                <div className={s.cardHeadRight}>
                  <button
                    type="button"
                    className={s.editorialLink}
                    onClick={() => goAndClose('/pomodoro')}
                  >
                    <span>专注页</span>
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

              <div className={s.pomoBody}>
                {!pomoActive ? (
                  <div className={s.pomoTaskWrap}>
                    <input
                      type="text"
                      className={s.fieldInput}
                      value={pomoTaskInput}
                      onChange={e => setPomoTaskInput(e.target.value)}
                      placeholder="此刻想专注什么？"
                      aria-label="专注任务名称"
                    />
                  </div>
                ) : (
                  <div className={s.pomoActiveTag}>
                    <span
                      className={s.pomoLiveDot}
                      data-mode={timerMode}
                      data-paused={isPaused || undefined}
                      aria-hidden
                    />
                    <span>{currentTask || (timerMode === 'break' ? tr('休息') : tr('专注学习'))}</span>
                  </div>
                )}

                <div
                  className={s.pomoClock}
                  data-running={isRunning || undefined}
                  data-mode={timerMode}
                  aria-live="off"
                >
                  {pomoActive ? formatClock(remainingTime) : formatClock(presetMinutes * 60)}
                </div>

                {!pomoActive && (
                  <div className={s.pomoPresets} role="group" aria-label="专注时长预设">
                    {POMO_PRESETS.map(mins => (
                      <button
                        key={mins}
                        type="button"
                        className={s.presetBtn}
                        aria-pressed={presetMinutes === mins}
                        onClick={() => setPresetMinutes(mins)}
                      >
                        {`${mins} 分`}
                      </button>
                    ))}
                  </div>
                )}

                {needsOvertimeConfirm ? (
                  <>
                    <p className={s.overtimeNote}>上次专注已超时，请确认记录方式</p>
                    <div className={s.pomoActions}>
                      <Button variant="primary" size="sm" onClick={() => resolveOvertime('completed')}>
                        记为完成
                      </Button>
                      <Button variant="ghost" size="sm" onClick={() => resolveOvertime('discard')}>
                        放弃
                      </Button>
                    </div>
                  </>
                ) : !pomoActive ? (
                  <div className={s.pomoActions}>
                    <Button
                      variant="primary"
                      size="sm"
                      icon={<Play />}
                      onClick={() => startTimer(pomoTaskInput.trim() || tr('专注学习'), presetMinutes)}
                    >
                      开始专注
                    </Button>
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() => startBreakTimer(5)}
                    >
                      休息 5 分
                    </Button>
                  </div>
                ) : isRunning ? (
                  <div className={s.pomoActions}>
                    <Button variant="secondary" size="sm" icon={<Pause />} onClick={pauseTimer}>
                      暂停
                    </Button>
                    <Button variant="ghost" size="sm" icon={<RotateCcw />} onClick={() => resetTimer()}>
                      重置
                    </Button>
                  </div>
                ) : (
                  <div className={s.pomoActions}>
                    <Button variant="primary" size="sm" icon={<Play />} onClick={resumeTimer}>
                      继续
                    </Button>
                    <Button variant="secondary" size="sm" onClick={() => startBreakTimer(5)}>
                      休息 5 分
                    </Button>
                    <Button variant="ghost" size="sm" icon={<RotateCcw />} onClick={() => resetTimer()}>
                      重置
                    </Button>
                  </div>
                )}
              </div>
            </>
          )}
        </div>
      )}
    </div>
  )
}
