import { create } from 'zustand'
import { createJSONStorage, persist } from 'zustand/middleware'
import * as pomodoroApi from '../services/pomodoroApi'
import type { PomodoroStartResponse } from '../services/pomodoroApi'
import type { CoachStartedPomodoro } from '../services/chatApi'
import { clearPomodoroReminder, setPomodoroReminder } from '../services/desktopReminder'
import { getDesktopPreference, setDesktopPreference } from '../services/desktopPreferences'
import { captureApiSession } from '../services/sessionScope'
import { getApiErrorMessage } from '../services/apiClient'
import { queryClient, qk } from '../app/queryClient'
import { epochDate, epochIso, localDay, parseServerTime, toLocalDay } from '../lib/dates'

export interface PomodoroRecord {
  id: string
  backendId?: number
  taskId?: number | null
  studySessionId?: number | null
  taskName: string
  duration: number // in minutes
  completedAt: string // ISO date string
  date: string // YYYY-MM-DD format for easy grouping
  synced?: boolean
  completed?: boolean
  note?: string | null
  stopReason?: pomodoroApi.StopReason | null
  startedAt?: string
  plannedDuration?: number
  coachActionAttemptId?: string | null
}

interface PomodoroStats {
  todayCount: number
  todayMinutes: number
  weekCount: number
  weekMinutes: number
  weeklyData: { date: string; count: number; minutes: number }[]
}

// 任务时长分布（用于饼图）
export interface TaskDistributionItem {
  taskName: string
  minutes: number
  count: number
  percentage: number
  color: string
}

// 累计统计
export interface CumulativeStats {
  totalCount: number
  totalMinutes: number
  totalHours: number
  dailyAverageMinutes: number
  firstRecordDate: string | null
  activeDays: number
}

// 时间范围类型
export type DateRange = 'day' | 'week' | 'month' | 'all'
export type PomodoroMode = 'focus' | 'break'

interface PomodoroState {
  pendingCompletion: PomodoroRecord | null
  currentStudySessionId: number | null
  soundEnabled: boolean
  setSoundEnabled: (enabled: boolean) => void
  dismissCompletion: () => void
  // Current timer state
  isRunning: boolean
  isPaused: boolean
  remainingTime: number // in seconds
  currentTask: string
  currentTaskId: number | null
  duration: number // in minutes
  focusDuration: number // in minutes
  breakDuration: number // in minutes
  timerMode: PomodoroMode
  currentBackendId: number | null
  currentCoachActionAttemptId: string | null
  currentStartRequestKey: string | null
  startedAt: number | null
  pausedAt: number | null
  pausedTotalMs: number
  needsOvertimeConfirm: boolean
  backgroundImage: string | null

  // Records
  records: PomodoroRecord[]

  // Sync state
  backendOnline: boolean
  migrated: boolean
  lastSyncError: string | null

  // Actions
  startTimer: (taskName: string, duration: number, taskId?: number | null, coachActionAttemptId?: string | null) => void
  syncStartedFromCoach: (pomodoro: CoachStartedPomodoro) => void
  cancelAccidentalStart: () => boolean
  startBreakTimer: (durationOverride?: number) => void
  setBreakDuration: (duration: number) => void
  pauseTimer: () => void
  resumeTimer: () => void
  completeTimer: (actualSeconds?: number, options?: { startBreak?: boolean; completed?: boolean; note?: string; stopReason?: 'early_done' | 'interrupted' | 'distracted'; completedAt?: Date }) => void
  resolveOvertime: (decision: 'completed' | 'interrupted' | 'discard') => void
  resetTimer: (durationOverride?: number) => void
  tick: () => void
  addRecord: (taskName: string, duration: number) => void
  setBackgroundImage: (backgroundImage: string | null) => void
  loadBackgroundImagePreference: () => Promise<void>

  // Sync actions
  syncPendingRecords: () => Promise<void>
  migrateLocalRecords: () => Promise<void>
  refreshRecordsFromBackend: () => Promise<void>

  // Stats
  getStats: () => PomodoroStats
  getTodayRecords: () => PomodoroRecord[]
  getWeekRecords: () => PomodoroRecord[]

  // Enhanced Stats
  getTaskDistribution: (range: DateRange) => TaskDistributionItem[]
  getCumulativeStats: () => CumulativeStats
  getRecordsByRange: (range: DateRange) => PomodoroRecord[]
}

const getDateString = (date: Date = new Date()) => localDay(date)

export const ACCIDENTAL_START_GRACE_MS = 5_000
export const STALE_COMPLETION_GRACE_SECONDS = 120
const MAX_RECORDS = 500
const BACKEND_REFRESH_LIMIT = 500
export const POMODORO_BACKGROUND_PREFERENCE_KEY = 'pomodoro.background'
let accountGeneration = 0
let accountUserId: number | null = null
let accountStorageId = 'anonymous'
let syncFlight: Promise<void> | null = null
let syncingFromStorage = false
const accountScope = () => {
  const generation = accountGeneration
  const session = captureApiSession()
  return { session, current: () => generation === accountGeneration && !session.signal.aborted }
}
const backgroundKey = () => `${POMODORO_BACKGROUND_PREFERENCE_KEY}:${accountStorageId}`
const trimRecords = (records: PomodoroRecord[]) => [
  ...records.filter(r => r.synced !== true),
  ...records.filter(r => r.synced === true).slice(0, MAX_RECORDS),
]

const emptyTimer = {
  isRunning: false, isPaused: false, remainingTime: 1500, currentTask: '', currentTaskId: null,
  duration: 25, focusDuration: 25, breakDuration: 5, timerMode: 'focus' as PomodoroMode,
  currentStudySessionId: null, currentBackendId: null, currentCoachActionAttemptId: null, currentStartRequestKey: null,
  startedAt: null, pausedAt: null, pausedTotalMs: 0, needsOvertimeConfirm: false,
}

const PERSISTED_KEYS = [
  'isRunning', 'isPaused', 'remainingTime', 'currentTask', 'currentTaskId',
  'currentStudySessionId', 'pendingCompletion', 'soundEnabled', 'duration',
  'timerMode', 'currentBackendId', 'currentStartRequestKey', 'currentCoachActionAttemptId',
  'startedAt', 'pausedAt', 'pausedTotalMs', 'needsOvertimeConfirm',
  'backgroundImage', 'records', 'migrated', 'focusDuration', 'breakDuration',
] as const

export function getPomodoroStorageKey(): string | null {
  return accountUserId === null ? null : (usePomodoroStore.persist.getOptions().name ?? null)
}

function parsePersistedState(raw: string | null): Partial<PomodoroState> | null {
  if (!raw) return null
  try {
    const parsed = JSON.parse(raw) as { state?: Record<string, unknown> } | null
    if (!parsed || typeof parsed !== 'object' || !parsed.state || typeof parsed.state !== 'object') return null
    const patch: Record<string, unknown> = {}
    for (const key of PERSISTED_KEYS) {
      if (Object.prototype.hasOwnProperty.call(parsed.state, key)) {
        patch[key] = parsed.state[key]
      }
    }
    return patch as Partial<PomodoroState>
  } catch {
    return null
  }
}

export function syncPomodoroFromStorageEvent(event: StorageEvent): boolean {
  const activeKey = getPomodoroStorageKey()
  if (!activeKey) return false
  if (event.storageArea !== null && event.storageArea !== window.localStorage) return false
  if (event.key !== activeKey) return false

  const prev = usePomodoroStore.getState()
  const prevRunning = prev.isRunning && !prev.isPaused
  const raw = event.newValue !== undefined && event.newValue !== null ? event.newValue : localStorage.getItem(activeKey)
  const patch = raw === null ? { ...emptyTimer } : parsePersistedState(raw)
  if (!patch) return false

  syncingFromStorage = true
  try {
    usePomodoroStore.setState(patch)
  } finally {
    syncingFromStorage = false
  }

  const next = usePomodoroStore.getState()
  if (prevRunning && (!next.isRunning || next.isPaused)) {
    clearDesktopReminder()
  }
  return true
}

export async function switchPomodoroAccount(userId: number | null, createdAt?: string) {
  ++accountGeneration
  accountUserId = null // Reset must never overwrite the previous account's persisted state.
  syncFlight = null
  clearDesktopReminder()
  usePomodoroStore.setState({ ...emptyTimer, records: [], backgroundImage: null,
    migrated: false, backendOnline: false, lastSyncError: null, pendingCompletion: null, soundEnabled: true })
  accountStorageId = createdAt ? `${userId}:${encodeURIComponent(createdAt)}` : String(userId)
  usePomodoroStore.persist.setOptions({ name: `pomodoro-storage:user:${accountStorageId}` })
  accountUserId = userId
  if (userId !== null) await usePomodoroStore.persist.rehydrate()
}


interface PomodoroBackgroundPreference {
  backgroundImage: string | null
}

const getDateFromIso = (value: string) => {
  return toLocalDay(value) ?? getDateString()
}

const parseTimestamp = (value: string | null | undefined) => {
  return parseServerTime(value)?.getTime() ?? Number.NaN
}

const sortRecordsByCompletedAt = (records: PomodoroRecord[]) => {
  return [...records].sort((a, b) => parseTimestamp(b.completedAt) - parseTimestamp(a.completedAt))
}

const normalizePomodoroBackgroundPreference = (value: unknown): PomodoroBackgroundPreference | null => {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null
  if (!Object.prototype.hasOwnProperty.call(value, 'backgroundImage')) return null

  const backgroundImage = (value as Partial<PomodoroBackgroundPreference>).backgroundImage
  if (backgroundImage === null || typeof backgroundImage === 'string') {
    return { backgroundImage }
  }

  return null
}

const mergeRecords = (backendRecords: PomodoroRecord[], localRecords: PomodoroRecord[]) => {
  const ids = new Set<string>(), backendIds = new Set<number>()
  const merged: PomodoroRecord[] = []
  for (const record of [...localRecords.filter(r => r.synced !== true), ...backendRecords, ...localRecords]) {
    if (ids.has(record.id) || (record.backendId !== undefined && backendIds.has(record.backendId))) continue
    ids.add(record.id)
    if (record.backendId !== undefined) backendIds.add(record.backendId)
    merged.push(record)
  }
  return trimRecords(sortRecordsByCompletedAt(merged))
}

const toRecord = (pomodoro: PomodoroStartResponse, completedAtOverride?: string): PomodoroRecord | null => {
  const completedAt = completedAtOverride ?? pomodoro.ended_at
  if (!completedAt) return null

  return {
    id: pomodoro.client_record_id || `backend-${pomodoro.id}`,
    completed: pomodoro.completed, stopReason: pomodoro.stop_reason, note: pomodoro.note,
    startedAt: pomodoro.started_at, coachActionAttemptId: pomodoro.coach_action_attempt_id,
    backendId: pomodoro.id,
    taskId: pomodoro.task_id,
    studySessionId: pomodoro.session_id,
    taskName: pomodoro.task_name?.trim() || '专注学习',
    duration: pomodoro.duration,
    plannedDuration: pomodoro.planned_duration ?? undefined,
    completedAt,
    date: getDateFromIso(completedAt),
    synced: true,
  }
}

const getWeekStart = () => {
  const now = new Date()
  const dayOfWeek = now.getDay()
  const diff = now.getDate() - dayOfWeek + (dayOfWeek === 0 ? -6 : 1)
  return new Date(now.setDate(diff))
}

const scheduleDesktopReminder = (taskName: string, durationMinutes: number, mode: PomodoroMode) => {
  void setPomodoroReminder({
    taskName,
    dueAt: Date.now() + durationMinutes * 60 * 1000,
    mode,
    silent: !usePomodoroStore.getState().soundEnabled,
  }).catch(() => undefined)
}

const clearDesktopReminder = () => {
  void clearPomodoroReminder().catch(() => undefined)
}

export const usePomodoroStore = create<PomodoroState>()(
  persist(
    (set, get) => ({
      pendingCompletion: null,
      soundEnabled: true,
      setSoundEnabled: enabled => {
        set({ soundEnabled: enabled })
        const state = get()
        if (state.isRunning && !state.isPaused) {
          scheduleDesktopReminder(state.currentTask || '专注学习', state.remainingTime / 60, state.timerMode)
        }
      },
      dismissCompletion: () => set({ pendingCompletion: null }),
      isRunning: false,
      isPaused: false,
      remainingTime: 25 * 60,
      currentTask: '',
      currentTaskId: null,
      duration: 25,
      focusDuration: 25,
      breakDuration: 5,
      timerMode: 'focus',
      currentBackendId: null,
      currentStudySessionId: null,
      currentCoachActionAttemptId: null,
      currentStartRequestKey: null,
      startedAt: null,
      pausedAt: null,
      pausedTotalMs: 0,
      needsOvertimeConfirm: false,
      backgroundImage: null,
      records: [],
      backendOnline: false,
      migrated: false,
      lastSyncError: null,

      startTimer: (taskName: string, duration: number, taskId?: number | null, coachActionAttemptId?: string | null) => {
        if (get().isRunning || get().isPaused) return
        const now = Date.now()
        const nextDuration = Math.max(1, Math.min(180, Math.floor(duration)))
        const scope = accountScope()
        const startRequestKey = crypto.randomUUID()
        set({
          isRunning: true,
          isPaused: false,
          remainingTime: nextDuration * 60,
          currentTask: taskName,
          currentTaskId: taskId ?? null,
          duration: nextDuration,
          focusDuration: nextDuration,
          timerMode: 'focus',
          currentBackendId: null,
          currentStudySessionId: null,
          currentCoachActionAttemptId: coachActionAttemptId ?? null,
          currentStartRequestKey: startRequestKey,
          pendingCompletion: null,
          startedAt: now,
          pausedAt: null,
          pausedTotalMs: 0,
          needsOvertimeConfirm: false,
        })
        scheduleDesktopReminder(taskName, nextDuration, 'focus')

        // Defer persistence during the accidental-click grace period: a quick cancellation
        // must not leave an orphaned backend session, learning event, or focus record.
        setTimeout(() => {
          const current = get()
          if (!scope.current() || current.currentStartRequestKey !== startRequestKey ||
              (!current.isRunning && !current.isPaused)) return
          void pomodoroApi.startPomodoro(taskName, nextDuration, taskId, coachActionAttemptId,
            startRequestKey, epochIso(now), scope.session)
          .then((res) => {
            if (!scope.current()) return
            set((state) => ({
              ...(state.currentStartRequestKey === startRequestKey ? { currentBackendId: res.id, currentStudySessionId: res.session_id ?? null } : {}),
              records: state.records.map(r => r.id === startRequestKey ? { ...r, backendId: res.id, studySessionId: res.session_id ?? null } : r),
              pendingCompletion: state.pendingCompletion?.id === startRequestKey ? { ...state.pendingCompletion, backendId: res.id, studySessionId: res.session_id ?? null } : state.pendingCompletion,
              backendOnline: true,
            }))
          })
          .then(() => { if (scope.current()) void queryClient.invalidateQueries({ queryKey: qk.currentStudySession }) })
          .catch(() => { if (scope.current()) set({ backendOnline: false }) })
        }, ACCIDENTAL_START_GRACE_MS)
      },

      cancelAccidentalStart: () => {
        const state = get()
        if (state.timerMode !== 'focus' || (!state.isRunning && !state.isPaused) ||
            state.startedAt === null || Date.now() - state.startedAt >= ACCIDENTAL_START_GRACE_MS) return false
        get().resetTimer()
        return true
      },

      syncStartedFromCoach: (pomodoro: CoachStartedPomodoro) => {
        if (!pomodoro || typeof pomodoro.id !== 'number') return
        const current = get()
        if (current.isRunning && current.currentBackendId === pomodoro.id) return
        const now = Date.now()
        const nextDuration = Math.max(1, Math.min(180, Math.round(Number(pomodoro.duration) || 25)))
        const taskName = pomodoro.task_name?.trim() || '专注学习'
        const totalSeconds = nextDuration * 60
        const parsedStart = parseTimestamp(pomodoro.started_at)
        let startedMs = now
        let remainingTime = Math.max(60, totalSeconds)
        if (Number.isFinite(parsedStart) && parsedStart <= now) {
          const elapsedMs = now - parsedStart
          if (elapsedMs > 5_000 && elapsedMs < totalSeconds * 1000) {
            startedMs = parsedStart
            remainingTime = Math.max(60, totalSeconds - Math.floor(elapsedMs / 1000))
          }
        }
        set({
          isRunning: true,
          isPaused: false,
          timerMode: 'focus',
          currentTask: taskName,
          currentTaskId: pomodoro.task_id ?? null,
          currentBackendId: pomodoro.id,
          currentStudySessionId: null,
          currentCoachActionAttemptId: null,
          currentStartRequestKey: null,
          pendingCompletion: null,
          duration: nextDuration,
          focusDuration: nextDuration,
          remainingTime,
          startedAt: startedMs,
          pausedAt: null,
          pausedTotalMs: 0,
          needsOvertimeConfirm: false,
          backendOnline: true,
          lastSyncError: null,
        })
        scheduleDesktopReminder(taskName, remainingTime / 60, 'focus')
        void queryClient.invalidateQueries({ queryKey: qk.pomodoroDaily(7) })
        void queryClient.invalidateQueries({ queryKey: qk.dayProgress })
        void queryClient.invalidateQueries({ queryKey: qk.dashboard })
        void queryClient.invalidateQueries({ queryKey: qk.currentStudySession })
        void queryClient.invalidateQueries({ queryKey: ['today'] })
      },

      startBreakTimer: (durationOverride?: number) => {
        const now = Date.now()
        const { breakDuration } = get()
        const nextDuration = Math.max(1, Math.min(60, Math.floor(durationOverride ?? breakDuration)))
        set({
          isRunning: true,
          isPaused: false,
          remainingTime: nextDuration * 60,
          currentTask: '休息',
          currentTaskId: null,
          duration: nextDuration,
          timerMode: 'break',
          currentBackendId: null,
          currentStudySessionId: null,
          currentCoachActionAttemptId: null,
          currentStartRequestKey: null,
          startedAt: now,
          pausedAt: null,
          pausedTotalMs: 0,
          needsOvertimeConfirm: false,
        })
        scheduleDesktopReminder('休息', nextDuration, 'break')
      },

      setBreakDuration: (duration: number) => {
        const nextDuration = Math.max(1, Math.min(60, Math.floor(duration)))
        set({ breakDuration: nextDuration })
      },

      pauseTimer: () => {
        const before = get()
        if (!before.isRunning || before.isPaused) return
        get().tick()
        if (!get().isRunning || get().startedAt !== before.startedAt || get().timerMode !== before.timerMode) return
        const now = Date.now()
        set({ isRunning: false, isPaused: true, pausedAt: now })
        clearDesktopReminder()
      },

      resumeTimer: () => {
        const { pausedAt, pausedTotalMs, remainingTime, currentTask, timerMode, needsOvertimeConfirm } = get()
        if (needsOvertimeConfirm) return
        const now = Date.now()
        const nextPausedTotalMs = pausedAt ? pausedTotalMs + (now - pausedAt) : pausedTotalMs
        set({ isRunning: true, isPaused: false, pausedAt: null, pausedTotalMs: nextPausedTotalMs })
        scheduleDesktopReminder(currentTask || (timerMode === 'break' ? '休息' : '专注学习'), Math.max(1 / 60, remainingTime / 60), timerMode)
      },

      completeTimer: (
        actualSecondsOverride?: number,
        options?: { startBreak?: boolean; completed?: boolean; note?: string; stopReason?: 'early_done' | 'interrupted' | 'distracted'; completedAt?: Date },
      ) => {
        const {
          currentTask,
          currentTaskId,
          currentStudySessionId,
          duration,
          focusDuration,
          currentBackendId,
          currentStartRequestKey,
          currentCoachActionAttemptId,
          startedAt,
          pausedTotalMs,
          pausedAt,
          timerMode,
          breakDuration,
        } = get()
        if (timerMode === 'break') {
          clearDesktopReminder()
          set({
            isRunning: false,
            isPaused: false,
            remainingTime: focusDuration * 60,
            currentTask: '',
            currentTaskId: null,
            duration: focusDuration,
            timerMode: 'focus',
            currentBackendId: null,
            currentStudySessionId: null,
            currentCoachActionAttemptId: null,
            currentStartRequestKey: null,
            startedAt: null,
            pausedAt: null,
            pausedTotalMs: 0,
            needsOvertimeConfirm: false,
          })
          return
        }

        const totalSeconds = duration * 60
        const now = Date.now()
        const elapsedMs = startedAt ? Math.max(0, (pausedAt ?? now) - startedAt - pausedTotalMs) : totalSeconds * 1000
        const elapsedSeconds = Math.floor(elapsedMs / 1000)
        const actualSeconds = Math.max(0, Math.min(totalSeconds, actualSecondsOverride ?? elapsedSeconds))
        const rawMinutes = actualSeconds / 60
        const actualMinutes = Math.max(0.1, Math.round(rawMinutes * 10) / 10)

        // Add local record immediately (optimistic)
        if (currentTask) {
          const finishedAt = options?.completedAt ?? new Date()
          const newRecord: PomodoroRecord = {
            id: currentStartRequestKey || crypto.randomUUID(),
            completed: options?.completed ?? true, stopReason: options?.stopReason, note: options?.note,
            startedAt: startedAt ? epochIso(startedAt) : undefined,
            plannedDuration: duration, coachActionAttemptId: currentCoachActionAttemptId,
            backendId: currentBackendId ?? undefined,
            taskId: currentTaskId,
            studySessionId: currentStudySessionId,
            taskName: currentTask,
            duration: actualMinutes,
            completedAt: finishedAt.toISOString(),
            date: getDateString(finishedAt),
            synced: false,
          }
          set((state) => ({
            records: trimRecords([newRecord, ...state.records]),
            pendingCompletion: newRecord.completed ? newRecord : state.pendingCompletion,
          }))

          void get().syncPendingRecords()
        }

        if (options?.startBreak !== true || options?.completed === false) {
          clearDesktopReminder()
          set({
            isRunning: false,
            isPaused: false,
            remainingTime: focusDuration * 60,
            currentTask: '',
            currentTaskId: null,
            duration: focusDuration,
            timerMode: 'focus',
            currentBackendId: null,
            currentStudySessionId: null,
            currentCoachActionAttemptId: null,
            currentStartRequestKey: null,
            startedAt: null,
            pausedAt: null,
            pausedTotalMs: 0,
            needsOvertimeConfirm: false,
          })
          return
        }

        get().startBreakTimer(breakDuration)
      },

      resolveOvertime: (decision) => {
        const { startedAt, pausedTotalMs, duration, needsOvertimeConfirm } = get()
        if (!needsOvertimeConfirm) return
        if (decision === 'discard') {
          get().resetTimer()
          return
        }
        const totalSeconds = duration * 60
        const expectedEndMs = startedAt !== null
          ? startedAt + pausedTotalMs + totalSeconds * 1000
          : Date.now()
        const completedAt = epochDate(expectedEndMs)
        if (decision === 'completed') {
          get().completeTimer(totalSeconds, { startBreak: false, completed: true, completedAt })
        } else {
          get().completeTimer(totalSeconds, {
            startBreak: false,
            completed: false,
            stopReason: 'interrupted',
            completedAt,
          })
        }
      },

      resetTimer: (durationOverride?: number) => {
        clearDesktopReminder()
        const { focusDuration } = get()
        const nextDuration = durationOverride !== undefined
          ? Math.max(1, Math.min(180, Math.floor(durationOverride)))
          : focusDuration
        set({
          isRunning: false,
          isPaused: false,
          remainingTime: nextDuration * 60,
          duration: nextDuration,
          focusDuration: nextDuration,
          timerMode: 'focus',
          currentTask: '',
          currentTaskId: null,
          currentBackendId: null,
          currentStudySessionId: null,
          currentCoachActionAttemptId: null,
          currentStartRequestKey: null,
          startedAt: null,
          pausedAt: null,
          pausedTotalMs: 0,
          needsOvertimeConfirm: false,
        })
      },

      tick: () => {
        const { duration, startedAt, pausedTotalMs, completeTimer, isRunning, isPaused, timerMode, currentStartRequestKey } = get()
        if (!startedAt || !isRunning || isPaused) return

        // Avoid duplicate completion if another tab already updated this account's storage.
        const activeKey = getPomodoroStorageKey()
        if (activeKey) {
          const persisted = parsePersistedState(localStorage.getItem(activeKey))
          if (persisted && (
            persisted.isRunning === false ||
            persisted.isPaused === true ||
            (currentStartRequestKey && persisted.currentStartRequestKey !== currentStartRequestKey)
          )) {
            syncingFromStorage = true
            try {
              set(persisted)
            } finally {
              syncingFromStorage = false
            }
            if (!get().isRunning || get().isPaused) clearDesktopReminder()
            return
          }
        }

        const now = Date.now()
        const totalSeconds = duration * 60
        const expectedEndMs = startedAt + pausedTotalMs + totalSeconds * 1000
        const elapsedMs = Math.max(0, now - startedAt - pausedTotalMs)
        const elapsedSeconds = Math.floor(elapsedMs / 1000)
        const remainingTime = Math.max(totalSeconds - elapsedSeconds, 0)
        if (remainingTime <= 0) {
          const overtimeMs = now - expectedEndMs
          if (timerMode === 'focus' && overtimeMs > STALE_COMPLETION_GRACE_SECONDS * 1000) {
            clearDesktopReminder()
            set({
              isRunning: false,
              isPaused: true,
              remainingTime: 0,
              pausedAt: expectedEndMs,
              needsOvertimeConfirm: true,
            })
            return
          }
          completeTimer(totalSeconds, { completedAt: epochDate(expectedEndMs) })
        } else {
          set({ remainingTime })
        }
      },

      addRecord: (taskName: string, duration: number) => {
        const now = new Date()
        const newRecord: PomodoroRecord = {
          id: crypto.randomUUID(),
          completed: true,
          taskName,
          duration,
          completedAt: now.toISOString(),
          date: getDateString(now),
          synced: false,
        }
        set((state) => ({
          records: trimRecords([newRecord, ...state.records]),
        }))
      },

      setBackgroundImage: (backgroundImage: string | null) => {
        set({ backgroundImage })
        void setDesktopPreference<PomodoroBackgroundPreference>(
          backgroundKey(),
          { backgroundImage },
        )
      },

      loadBackgroundImagePreference: async () => {
        const scope = accountScope()
        const desktopPreference = normalizePomodoroBackgroundPreference(
          await getDesktopPreference<PomodoroBackgroundPreference>(backgroundKey()),
        )

        if (!scope.current()) return
        if (desktopPreference) {
          set({ backgroundImage: desktopPreference.backgroundImage })
          return
        }

        void setDesktopPreference<PomodoroBackgroundPreference>(
          backgroundKey(),
          { backgroundImage: get().backgroundImage },
        )
      },

      syncPendingRecords: async () => {
        if (syncFlight) return syncFlight
        const scope = accountScope()
        const run = async () => {
          try {
            while (scope.current()) {
              const pending = get().records.filter(r => r.synced !== true).slice(0, 500)
              if (!pending.length) return
              const res = await pomodoroApi.batchCreatePomodoros(pending.map(r => ({
                task_name: r.taskName, duration: r.duration, task_id: r.taskId ?? null,
                client_record_id: r.id, backend_id: r.backendId, started_at: r.startedAt,
                completed: r.completed ?? true, stop_reason: r.stopReason, note: r.note,
                planned_duration: r.plannedDuration, coach_action_attempt_id: r.coachActionAttemptId,
              })), pending.map(r => r.completedAt), scope.session)
              if (!scope.current()) return
              if (res.ids.length !== pending.length) throw new Error('同步结果不完整，原记录已保留')
              const syncedIds = new Map(pending.map((r, i) => [r.id, res.ids[i]]))
              set(state => ({ records: trimRecords(state.records.map(r => syncedIds.has(r.id)
                ? { ...r, synced: true, backendId: syncedIds.get(r.id) } : r)),
                backendOnline: true, lastSyncError: null }))
            }
          } catch (error) {
            if (scope.current()) set({ backendOnline: false,
              lastSyncError: getApiErrorMessage(error, '同步失败，记录已保留，联网后可重试') })
          }
        }
        const flight = run().finally(() => { if (syncFlight === flight) syncFlight = null })
        syncFlight = flight
        return flight
      },

      migrateLocalRecords: async () => {
        const scope = accountScope()
        await get().syncPendingRecords()
        if (scope.current()) set({ migrated: get().records.every(r => r.synced === true) })
      },

      refreshRecordsFromBackend: async () => {
        const scope = accountScope()
        try {
          const recent = await pomodoroApi.getRecentPomodoros(BACKEND_REFRESH_LIMIT, scope.session)
          if (!scope.current()) return
          const endedRecords = recent.filter(p => p.ended_at).map(p => toRecord(p))
            .filter((r): r is PomodoroRecord => r !== null)
          const active = recent.find(p => !p.ended_at && p.time_basis !== 'legacy' && p.time_basis !== 'mixed')
          const ownsTimer = get().startedAt !== null
          const activeState: Partial<PomodoroState> = {}
          if (active && !ownsTimer) {
            const start = parseTimestamp(active.started_at)
            if (Number.isFinite(start)) {
              const remaining = Math.max(0, Math.round(active.duration * 60 - (Date.now() - start) / 1000))
              Object.assign(activeState, { ...emptyTimer,
                isRunning: remaining > 0, isPaused: remaining === 0, remainingTime: remaining,
                currentTask: active.task_name || '专注学习', currentTaskId: active.task_id,
                currentStudySessionId: active.session_id ?? null,
                duration: active.duration, focusDuration: active.duration,
                currentBackendId: active.id, currentStartRequestKey: active.client_record_id ?? null,
                currentCoachActionAttemptId: active.coach_action_attempt_id ?? null,
                startedAt: start, pausedAt: remaining === 0 ? start + active.duration * 60 * 1000 : null,
                needsOvertimeConfirm: remaining === 0,
              })
              // Expired server records require an explicit outcome; wall time alone
              // is not evidence of completed focus (the other device may be paused).
              if (remaining > 0) scheduleDesktopReminder(active.task_name || '专注学习', remaining / 60, 'focus')
            }
          }
          set(state => ({ records: mergeRecords(endedRecords, state.records), backendOnline: true,
            lastSyncError: state.records.some(r => r.synced !== true) ? state.lastSyncError : null, ...activeState }))
        } catch (error) {
          if (scope.current()) set({ backendOnline: false, lastSyncError: getApiErrorMessage(error, '刷新失败') })
        }
      },

      getTodayRecords: () => {
        const today = getDateString()
        return get().records.filter((r) => r.date === today)
      },

      getWeekRecords: () => {
        const weekStart = getDateString(getWeekStart())
        return get().records.filter((r) => r.date >= weekStart)
      },

      getStats: () => {
        const today = getDateString()
        const weekStart = getDateString(getWeekStart())
        const records = get().records

        const todayRecords = records.filter((r) => r.date === today)
        const weekRecords = records.filter((r) => r.date >= weekStart)

        // Generate weekly data for chart
        const weeklyData: { date: string; count: number; minutes: number }[] = []
        const weekStartDate = getWeekStart()

        for (let i = 0; i < 7; i++) {
          const date = new Date(weekStartDate.getTime())
          date.setDate(date.getDate() + i)
          const dateStr = getDateString(date)
          const dayRecords = records.filter((r) => r.date === dateStr)
          weeklyData.push({
            date: dateStr,
            count: dayRecords.filter(r => r.completed !== false).length,
            minutes: dayRecords.reduce((sum, r) => sum + r.duration, 0),
          })
        }

        return {
          todayCount: todayRecords.filter(r => r.completed !== false).length,
          todayMinutes: todayRecords.reduce((sum, r) => sum + r.duration, 0),
          weekCount: weekRecords.filter(r => r.completed !== false).length,
          weekMinutes: weekRecords.reduce((sum, r) => sum + r.duration, 0),
          weeklyData,
        }
      },

      // 按时间范围筛选记录
      getRecordsByRange: (range: DateRange) => {
        const records = get().records
        const today = getDateString()

        switch (range) {
          case 'day':
            return records.filter((r) => r.date === today)
          case 'week':
            const weekStart = getDateString(getWeekStart())
            return records.filter((r) => r.date >= weekStart)
          case 'month':
            const monthStart = today.substring(0, 7) + '-01'
            return records.filter((r) => r.date >= monthStart)
          case 'all':
          default:
            return records
        }
      },

      // 按任务分组统计时长分布（饼图数据）
      getTaskDistribution: (range: DateRange) => {
        const records = get().getRecordsByRange(range)

        // 按任务名分组统计
        const taskMap = new Map<string, { minutes: number; count: number }>()
        for (const r of records) {
          const existing = taskMap.get(r.taskName) || { minutes: 0, count: 0 }
          taskMap.set(r.taskName, {
            minutes: existing.minutes + r.duration,
            count: existing.count + 1,
          })
        }

        // 计算总时长
        const totalMinutes = records.reduce((sum, r) => sum + r.duration, 0)

        // 饼图颜色调色板（墨与纸 · 低饱和暖学术色盘）
        const colors = [
          '#3D7A4A', // 鼠尾草绿
          '#35597C', // 靛青灰
          '#9E5E12', // 暖琥珀
          '#B45A46', // 赭石红
          '#48453F', // 炭墨灰
          '#5E8B82', // 松烟青
          '#8C6D46', // 驼褐
          '#6E5D7A', // 绛灰紫
          '#5E9970', // 浅苔绿
          '#6F6B63', // 暖石灰
        ]

        // 转换为数组并排序（按时长降序）
        const result: TaskDistributionItem[] = Array.from(taskMap.entries())
          .map(([taskName, data], index) => ({
            taskName,
            minutes: data.minutes,
            count: data.count,
            percentage: totalMinutes > 0 ? Math.round((data.minutes / totalMinutes) * 1000) / 10 : 0,
            color: colors[index % colors.length],
          }))
          .sort((a, b) => b.minutes - a.minutes)

        return result
      },

      // 累计统计
      getCumulativeStats: () => {
        const records = get().records

        if (records.length === 0) {
          return {
            totalCount: 0,
            totalMinutes: 0,
            totalHours: 0,
            dailyAverageMinutes: 0,
            firstRecordDate: null,
            activeDays: 0,
          }
        }

        const totalMinutes = records.reduce((sum, r) => sum + r.duration, 0)

        // 统计有记录的独立天数
        const uniqueDays = new Set(records.map((r) => r.date))
        const activeDays = uniqueDays.size

        // 找到最早的记录日期
        const sortedDates = Array.from(uniqueDays).sort()
        const firstRecordDate = sortedDates[0] || null

        return {
          totalCount: records.filter(r => r.completed !== false).length,
          totalMinutes,
          totalHours: Math.round(totalMinutes / 60 * 10) / 10,
          dailyAverageMinutes: activeDays > 0 ? Math.round((totalMinutes / activeDays) * 10) / 10 : 0,
          firstRecordDate,
          activeDays,
        }
      },
    }),
    {
      name: 'pomodoro-storage:anonymous',
      skipHydration: true,
      storage: createJSONStorage(() => ({
        getItem: key => accountUserId === null ? null : localStorage.getItem(key),
        setItem: (key, value) => { if (accountUserId !== null && !syncingFromStorage) localStorage.setItem(key, value) },
        removeItem: key => { if (accountUserId !== null && !syncingFromStorage) localStorage.removeItem(key) },
      })),
      partialize: (state) => ({
        isRunning: state.isRunning,
        isPaused: state.isPaused,
        remainingTime: state.remainingTime,
        currentTask: state.currentTask,
        currentTaskId: state.currentTaskId,
        currentStudySessionId: state.currentStudySessionId,
        pendingCompletion: state.pendingCompletion,
        soundEnabled: state.soundEnabled,
        duration: state.duration,
        timerMode: state.timerMode,
        currentBackendId: state.currentBackendId,
        currentStartRequestKey: state.currentStartRequestKey,
        currentCoachActionAttemptId: state.currentCoachActionAttemptId,
        startedAt: state.startedAt,
        pausedAt: state.pausedAt,
        pausedTotalMs: state.pausedTotalMs,
        needsOvertimeConfirm: state.needsOvertimeConfirm,
        backgroundImage: state.backgroundImage,
        records: state.records,
        migrated: state.migrated,
        focusDuration: state.focusDuration,
        breakDuration: state.breakDuration,
      }),
    }
  )
)
