import { beforeEach, describe, expect, it, vi } from 'vitest'

const pomodoroApiMock = vi.hoisted(() => ({
  startPomodoro: vi.fn().mockResolvedValue({ id: 7 }),
  completePomodoro: vi.fn().mockResolvedValue({ id: 7 }),
  batchCreatePomodoros: vi.fn().mockResolvedValue({ ids: [8] }),
  getRecentPomodoros: vi.fn().mockResolvedValue([]),
}))

vi.mock('../services/pomodoroApi', () => ({
  ...pomodoroApiMock,
}))

const reminderMock = vi.hoisted(() => ({
  setPomodoroReminder: vi.fn().mockResolvedValue(true),
  clearPomodoroReminder: vi.fn().mockResolvedValue(true),
}))

vi.mock('../services/desktopReminder', () => reminderMock)

const desktopPreferencesMock = vi.hoisted(() => ({
  getDesktopPreference: vi.fn().mockResolvedValue(null),
  setDesktopPreference: vi.fn().mockResolvedValue(true),
}))

vi.mock('../services/desktopPreferences', () => desktopPreferencesMock)

import { queryClient, qk } from '../app/queryClient'
import { setApiSessionUser } from '../services/sessionScope'
import {
  POMODORO_BACKGROUND_PREFERENCE_KEY,
  STALE_COMPLETION_GRACE_SECONDS,
  getPomodoroStorageKey,
  switchPomodoroAccount,
  syncPomodoroFromStorageEvent,
  usePomodoroStore,
} from './pomodoroStore'

describe('pomodoro desktop reminder sync', () => {
  it('ignores rapid repeated starts without losing the active identity', () => {
    usePomodoroStore.getState().startTimer('Read', 25)
    const id = usePomodoroStore.getState().currentStartRequestKey
    usePomodoroStore.getState().startTimer('Read', 25)
    expect(usePomodoroStore.getState().currentStartRequestKey).toBe(id)
    expect(pomodoroApiMock.startPomodoro).not.toHaveBeenCalled()
    vi.advanceTimersByTime(5_000)
    expect(pomodoroApiMock.startPomodoro).toHaveBeenCalledTimes(1)
  })

  it('drops an accidental start without a backend session, local record or native reminder', () => {
    usePomodoroStore.getState().startTimer('Misclick', 40, 47)
    vi.advanceTimersByTime(4_999)
    expect(usePomodoroStore.getState().cancelAccidentalStart()).toBe(true)
    expect(usePomodoroStore.getState().records).toHaveLength(0)
    expect(usePomodoroStore.getState().currentTaskId).toBeNull()
    expect(reminderMock.clearPomodoroReminder).toHaveBeenCalled()
    vi.advanceTimersByTime(10_000)
    expect(pomodoroApiMock.startPomodoro).not.toHaveBeenCalled()
    expect(pomodoroApiMock.batchCreatePomodoros).not.toHaveBeenCalled()
  })

  it('requires a normal stop once the 5-second grace period ends', () => {
    usePomodoroStore.getState().startTimer('Real work', 40)
    vi.advanceTimersByTime(5_000)
    expect(usePomodoroStore.getState().cancelAccidentalStart()).toBe(false)
    expect(pomodoroApiMock.startPomodoro).toHaveBeenCalledTimes(1)
  })

  it('preserves interrupted focus time without counting it as a completed pomodoro', async () => {
    usePomodoroStore.getState().startTimer('Read', 25)
    await Promise.resolve()
    usePomodoroStore.getState().completeTimer(300, { startBreak: false, completed: false, stopReason: 'interrupted' })
    expect(usePomodoroStore.getState().getStats()).toMatchObject({ todayCount: 0, todayMinutes: 5 })
    expect(usePomodoroStore.getState().getCumulativeStats()).toMatchObject({ totalCount: 0, totalMinutes: 5 })
  })

  it('never counts an ongoing pause as focus after window focus or explicit stop', async () => {
    usePomodoroStore.getState().startTimer('Read', 25)
    await Promise.resolve()
    vi.advanceTimersByTime(5 * 60 * 1000)
    usePomodoroStore.getState().pauseTimer()
    vi.advanceTimersByTime(30 * 60 * 1000)
    usePomodoroStore.getState().tick()
    expect(usePomodoroStore.getState().remainingTime).toBe(20 * 60)
    expect(usePomodoroStore.getState().records).toHaveLength(0)
    expect(pomodoroApiMock.completePomodoro).not.toHaveBeenCalled()
    usePomodoroStore.getState().completeTimer(undefined, { startBreak: false, completed: false, stopReason: 'interrupted' })
    expect(usePomodoroStore.getState().records[0].duration).toBe(5)
  })

  it('keeps pause accounting when the backend refresh returns the same active timer', async () => {
    usePomodoroStore.getState().startTimer('Read', 25)
    await Promise.resolve()
    vi.advanceTimersByTime(5 * 60 * 1000)
    usePomodoroStore.getState().pauseTimer()
    pomodoroApiMock.getRecentPomodoros.mockResolvedValueOnce([{ id: 7, duration: 25, task_name: 'Read', started_at: '2026-05-23T10:00:00Z', ended_at: null, completed: false }])
    await usePomodoroStore.getState().refreshRecordsFromBackend()
    expect(usePomodoroStore.getState().isPaused).toBe(true)
    expect(usePomodoroStore.getState().remainingTime).toBe(1200)
  })

  it('shows a completed focus summary without starting or pausing a break', () => {
    usePomodoroStore.getState().startTimer('Read', 25)
    vi.advanceTimersByTime(25 * 60 * 1000)
    usePomodoroStore.getState().pauseTimer()
    expect(usePomodoroStore.getState()).toMatchObject({ timerMode: 'focus', isRunning: false, isPaused: false })
    expect(usePomodoroStore.getState().records).toHaveLength(1)
    expect(usePomodoroStore.getState().pendingCompletion).toMatchObject({ taskName: 'Read', duration: 25, completed: true })
  })
  it('keeps account records isolated and ignores late start responses', async () => {
    let finish!: (value: { id: number }) => void
    pomodoroApiMock.startPomodoro.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    usePomodoroStore.getState().startTimer('A private timer', 25)
    vi.advanceTimersByTime(5_000)
    usePomodoroStore.getState().addRecord('A offline record', 5)
    setApiSessionUser(8)
    await switchPomodoroAccount(8)
    finish({ id: 77 })
    await Promise.resolve()
    expect(usePomodoroStore.getState().records).toHaveLength(0)
    expect(usePomodoroStore.getState().currentBackendId).toBeNull()
    expect(usePomodoroStore.getState().currentTask).toBe('')
    setApiSessionUser(7)
    await switchPomodoroAccount(7)
    expect(usePomodoroStore.getState().records[0].taskName).toBe('A offline record')
    expect(usePomodoroStore.getState().currentTask).toBe('A private timer')
  })

  it('retries the same record identity and preserves an interrupted outcome', async () => {
    pomodoroApiMock.batchCreatePomodoros.mockRejectedValueOnce(new Error('response lost'))
    usePomodoroStore.getState().startTimer('Read', 25)
    vi.advanceTimersByTime(5 * 60 * 1000)
    usePomodoroStore.getState().completeTimer(undefined, { completed: false, stopReason: 'distracted', note: '电话打断' })
    await usePomodoroStore.getState().syncPendingRecords()
    const first = pomodoroApiMock.batchCreatePomodoros.mock.calls[0][0][0]
    expect(usePomodoroStore.getState().records[0].synced).toBe(false)
    await usePomodoroStore.getState().syncPendingRecords()
    const retry = pomodoroApiMock.batchCreatePomodoros.mock.calls[1][0][0]
    expect(retry.client_record_id).toBe(first.client_record_id)
    expect(retry).toMatchObject({ completed: false, stop_reason: 'distracted', duration: 5, note: '电话打断' })
  })

  it('does not attribute ownerless legacy storage to the current account', async () => {
    localStorage.setItem('pomodoro-storage', JSON.stringify({ state: { records: [{ id: 'legacy', taskName: 'private' }] } }))
    await switchPomodoroAccount(8)
    expect(usePomodoroStore.getState().records).toHaveLength(0)
    expect(localStorage.getItem('pomodoro-storage')).toContain('private')
  })

  it('keeps the server session on the completed focus and isolates its summary on account switch', async () => {
    pomodoroApiMock.startPomodoro.mockResolvedValueOnce({ id: 9, session_id: 44 })
    usePomodoroStore.getState().startTimer('Chapter', 25, 12)
    vi.advanceTimersByTime(5_000)
    await Promise.resolve(); await Promise.resolve()
    expect(usePomodoroStore.getState().currentStudySessionId).toBe(44)
    vi.advanceTimersByTime(25 * 60 * 1000)
    usePomodoroStore.getState().tick()
    expect(usePomodoroStore.getState().pendingCompletion).toMatchObject({ taskId: 12, studySessionId: 44, duration: 25 })
    usePomodoroStore.getState().setSoundEnabled(false)
    setApiSessionUser(8)
    await switchPomodoroAccount(8)
    expect(usePomodoroStore.getState()).toMatchObject({ pendingCompletion: null, soundEnabled: true, currentStudySessionId: null })
  })

  it('reschedules the active native reminder silently when sound is turned off', () => {
    usePomodoroStore.getState().startTimer('Quiet study', 25)
    usePomodoroStore.getState().setSoundEnabled(false)
    expect(reminderMock.setPomodoroReminder).toHaveBeenLastCalledWith(expect.objectContaining({ taskName: 'Quiet study', silent: true }))
  })

  beforeEach(async () => {
    window.localStorage.clear()
    setApiSessionUser(7)
    await switchPomodoroAccount(7)
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-05-23T10:00:00Z'))
    vi.clearAllMocks()
    pomodoroApiMock.batchCreatePomodoros.mockResolvedValue({ ids: [8] })
    usePomodoroStore.setState({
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
      currentCoachActionAttemptId: null,
      currentStartRequestKey: null,
      startedAt: null,
      pausedAt: null,
      pausedTotalMs: 0,
      backgroundImage: null,
      records: [],
      backendOnline: false,
      migrated: false,
    })
    window.localStorage.clear()
  })

  it('schedules a desktop reminder when starting a focus timer', () => {
    usePomodoroStore.getState().startTimer('Read', 25)

    expect(reminderMock.setPomodoroReminder).toHaveBeenCalledWith({
      taskName: 'Read',
      dueAt: Date.parse('2026-05-23T10:25:00Z'),
      mode: 'focus',
      silent: false,
    })
  })

  it('clears desktop reminders when pausing and resetting', () => {
    usePomodoroStore.getState().startTimer('Read', 25)
    usePomodoroStore.getState().pauseTimer()
    usePomodoroStore.getState().resetTimer()

    expect(reminderMock.clearPomodoroReminder).toHaveBeenCalledTimes(2)
  })

  it('persists an active focus timer so it can survive a desktop restart', () => {
    usePomodoroStore.getState().startTimer('Read', 25)

    const stored = JSON.parse(window.localStorage.getItem('pomodoro-storage:user:7') || '{}')

    expect(stored.state).toMatchObject({
      isRunning: true,
      isPaused: false,
      remainingTime: 25 * 60,
      currentTask: 'Read',
      duration: 25,
      timerMode: 'focus',
      startedAt: Date.parse('2026-05-23T10:00:00Z'),
    })
  })

  it('loads completed records from the backend when local storage is empty after restart', async () => {
    pomodoroApiMock.getRecentPomodoros.mockResolvedValueOnce([
      {
        id: 42,
        chapter_id: null,
        task_id: null,
        task_name: 'Algorithms',
        started_at: '2026-05-23T08:30:00Z',
        ended_at: '2026-05-23T09:00:00Z',
        duration: 30,
        completed: true,
        note: null,
        created_at: '2026-05-23T08:30:00Z',
      },
    ])

    await usePomodoroStore.getState().refreshRecordsFromBackend()

    expect(usePomodoroStore.getState().records).toMatchObject([
      {
        id: 'backend-42',
        backendId: 42,
        taskId: null,
        taskName: 'Algorithms',
        duration: 30,
        completedAt: '2026-05-23T09:00:00Z',
        date: '2026-05-23',
        synced: true,
      },
    ])
  })

  it('recovers an active backend timer when reopening before it expires', async () => {
    pomodoroApiMock.getRecentPomodoros.mockResolvedValueOnce([
      {
        id: 43,
        chapter_id: null,
        task_id: 9,
        task_name: 'Databases',
        started_at: '2026-05-23T09:55:00Z',
        ended_at: null,
        duration: 25,
        completed: false,
        note: null,
        created_at: '2026-05-23T09:55:00Z',
      },
    ])

    await usePomodoroStore.getState().refreshRecordsFromBackend()

    expect(usePomodoroStore.getState()).toMatchObject({
      isRunning: true,
      isPaused: false,
      remainingTime: 20 * 60,
      currentTask: 'Databases',
      currentTaskId: 9,
      duration: 25,
      focusDuration: 25,
      timerMode: 'focus',
      currentBackendId: 43,
      startedAt: Date.parse('2026-05-23T09:55:00Z'),
      pausedAt: null,
      pausedTotalMs: 0,
    })
  })

  it('clears the current task when a focus timer is stopped without starting a break', () => {
    usePomodoroStore.getState().startTimer('Deep Work', 25)

    usePomodoroStore.getState().completeTimer(undefined, { startBreak: false })

    expect(usePomodoroStore.getState()).toMatchObject({
      isRunning: false,
      isPaused: false,
      currentTask: '',
      currentTaskId: null,
      timerMode: 'focus',
    })
  })

  it('closes the same backend timer when a Coach-linked focus timer is stopped immediately', async () => {
    pomodoroApiMock.startPomodoro.mockResolvedValueOnce({ id: 71 })
    pomodoroApiMock.completePomodoro.mockResolvedValueOnce({ id: 71 })

    usePomodoroStore.getState().startTimer('Coach focus', 5, null, 'ca-71')
    usePomodoroStore.getState().completeTimer(60, {
      startBreak: false,
      completed: false,
      stopReason: 'interrupted',
    })
    await Promise.resolve()
    await Promise.resolve()

    expect(pomodoroApiMock.batchCreatePomodoros).toHaveBeenCalledWith(
      [expect.objectContaining({ completed: false, stop_reason: 'interrupted', duration: 1,
        coach_action_attempt_id: 'ca-71', client_record_id: expect.any(String) })],
      [expect.any(String)], expect.any(Object),
    )
  })

  it('persists a custom background image and can reset it', () => {
    const backgroundImage = 'data:image/png;base64,cG9tb2Rvcm8='

    usePomodoroStore.getState().setBackgroundImage(backgroundImage)

    const stored = JSON.parse(window.localStorage.getItem('pomodoro-storage:user:7') || '{}')
    expect(stored.state.backgroundImage).toBe(backgroundImage)

    usePomodoroStore.getState().setBackgroundImage(null)

    const resetStored = JSON.parse(window.localStorage.getItem('pomodoro-storage:user:7') || '{}')
    expect(resetStored.state.backgroundImage).toBeNull()
  })

  it('saves custom background changes to desktop preferences', () => {
    const backgroundImage = '/api/images/pomodoro-new/raw'

    usePomodoroStore.getState().setBackgroundImage(backgroundImage)

    expect(desktopPreferencesMock.setDesktopPreference).toHaveBeenCalledWith(
      `${POMODORO_BACKGROUND_PREFERENCE_KEY}:7`,
      { backgroundImage },
    )

    usePomodoroStore.getState().setBackgroundImage(null)

    expect(desktopPreferencesMock.setDesktopPreference).toHaveBeenLastCalledWith(
      `${POMODORO_BACKGROUND_PREFERENCE_KEY}:7`,
      { backgroundImage: null },
    )
  })

  it('loads custom background from desktop preferences over stale current-origin storage', async () => {
    const staleBackground = '/api/images/pomodoro-old/raw'
    const desktopBackground = '/api/images/pomodoro-new/raw'
    usePomodoroStore.setState({ backgroundImage: staleBackground })
    desktopPreferencesMock.getDesktopPreference.mockResolvedValueOnce({ backgroundImage: desktopBackground })

    await usePomodoroStore.getState().loadBackgroundImagePreference()

    expect(usePomodoroStore.getState().backgroundImage).toBe(desktopBackground)
    const stored = JSON.parse(window.localStorage.getItem('pomodoro-storage:user:7') || '{}')
    expect(stored.state.backgroundImage).toBe(desktopBackground)
    expect(desktopPreferencesMock.setDesktopPreference).not.toHaveBeenCalled()
  })

  it('keeps an explicit default background from desktop preferences from reviving stale storage', async () => {
    usePomodoroStore.setState({ backgroundImage: '/api/images/pomodoro-old/raw' })
    desktopPreferencesMock.getDesktopPreference.mockResolvedValueOnce({ backgroundImage: null })

    await usePomodoroStore.getState().loadBackgroundImagePreference()

    expect(usePomodoroStore.getState().backgroundImage).toBeNull()
    const stored = JSON.parse(window.localStorage.getItem('pomodoro-storage:user:7') || '{}')
    expect(stored.state.backgroundImage).toBeNull()
    expect(desktopPreferencesMock.setDesktopPreference).not.toHaveBeenCalled()
  })

  it('requires user confirmation instead of auto-completing after overnight sleep (> 120s overtime)', () => {
    vi.setSystemTime(new Date('2026-05-23T23:30:00Z'))
    usePomodoroStore.getState().startTimer('Late study', 25)
    // Wake up next morning (well past 120s grace after 23:55:00Z)
    vi.setSystemTime(new Date('2026-05-24T09:00:00Z'))
    usePomodoroStore.getState().tick()

    expect(usePomodoroStore.getState()).toMatchObject({
      isRunning: false,
      isPaused: true,
      remainingTime: 0,
      needsOvertimeConfirm: true,
      pendingCompletion: null,
    })
    expect(usePomodoroStore.getState().records).toHaveLength(0)

    // Cannot resume an expired overtime timer without resolving it first
    usePomodoroStore.getState().resumeTimer()
    expect(usePomodoroStore.getState().isRunning).toBe(false)
    expect(usePomodoroStore.getState().needsOvertimeConfirm).toBe(true)

    // Confirming as completed attributes completion to the theoretical end time (23:55:00Z), not next morning
    usePomodoroStore.getState().resolveOvertime('completed')
    expect(usePomodoroStore.getState().needsOvertimeConfirm).toBe(false)
    expect(usePomodoroStore.getState().records).toHaveLength(1)
    expect(usePomodoroStore.getState().records[0]).toMatchObject({
      taskName: 'Late study',
      duration: 25,
      completed: true,
      completedAt: '2026-05-23T23:55:00.000Z',
    })
  })

  it('supports marking an overtime session as interrupted or discarding it', () => {
    vi.setSystemTime(new Date('2026-05-23T23:30:00Z'))
    usePomodoroStore.getState().startTimer('Interrupted overnight', 25)
    vi.setSystemTime(new Date('2026-05-24T08:00:00Z'))
    usePomodoroStore.getState().tick()
    expect(usePomodoroStore.getState().needsOvertimeConfirm).toBe(true)

    usePomodoroStore.getState().resolveOvertime('interrupted')
    expect(usePomodoroStore.getState().needsOvertimeConfirm).toBe(false)
    expect(usePomodoroStore.getState().records[0]).toMatchObject({
      taskName: 'Interrupted overnight',
      completed: false,
      stopReason: 'interrupted',
      completedAt: '2026-05-23T23:55:00.000Z',
    })

    // Second run: discard writes no record
    vi.setSystemTime(new Date('2026-05-24T23:30:00Z'))
    usePomodoroStore.getState().startTimer('Discard me', 25)
    vi.setSystemTime(new Date('2026-05-25T08:00:00Z'))
    usePomodoroStore.getState().tick()
    expect(usePomodoroStore.getState().needsOvertimeConfirm).toBe(true)

    usePomodoroStore.getState().resolveOvertime('discard')
    expect(usePomodoroStore.getState()).toMatchObject({
      isRunning: false,
      isPaused: false,
      needsOvertimeConfirm: false,
      currentTask: '',
    })
    expect(usePomodoroStore.getState().records).toHaveLength(1)
  })

  it('uses theoretical end time for normal background completions within the 120s grace window', () => {
    vi.setSystemTime(new Date('2026-05-23T23:34:00Z'))
    usePomodoroStore.getState().startTimer('Midnight study', 25)
    // 25m + 90s (within STALE_COMPLETION_GRACE_SECONDS = 120s) wakes up after midnight UTC
    vi.advanceTimersByTime((25 * 60 + Math.min(90, STALE_COMPLETION_GRACE_SECONDS)) * 1000)
    usePomodoroStore.getState().tick()

    expect(usePomodoroStore.getState().needsOvertimeConfirm).toBe(false)
    expect(usePomodoroStore.getState().records).toHaveLength(1)
    expect(usePomodoroStore.getState().records[0].completedAt).toBe('2026-05-23T23:59:00.000Z')
  })

  it('syncs cross-tab storage updates and prevents duplicate completions when another tab stops the timer', () => {
    usePomodoroStore.getState().startTimer('Shared tab study', 25)
    const key = getPomodoroStorageKey()!
    expect(key).toBe('pomodoro-storage:user:7')

    const stoppedPayload = JSON.stringify({
      state: {
        isRunning: false,
        isPaused: false,
        remainingTime: 1500,
        currentTask: '',
        currentTaskId: null,
        currentStartRequestKey: null,
        startedAt: null,
        pausedAt: null,
        pausedTotalMs: 0,
        needsOvertimeConfirm: false,
        records: [{
          id: 'tab-a-record',
          taskName: 'Shared tab study',
          duration: 10,
          completed: false,
          stopReason: 'interrupted',
          completedAt: '2026-05-23T10:10:00.000Z',
          date: '2026-05-23',
        }],
      },
      version: 0,
    })

    // Simulate Tab A updating localStorage and browser firing storage event in Tab B
    window.localStorage.setItem(key, stoppedPayload)
    const synced = syncPomodoroFromStorageEvent(new StorageEvent('storage', { key, newValue: stoppedPayload }))
    expect(synced).toBe(true)
    expect(usePomodoroStore.getState()).toMatchObject({
      isRunning: false,
      isPaused: false,
      currentTask: '',
    })
    expect(usePomodoroStore.getState().records).toHaveLength(1)
    expect(reminderMock.clearPomodoroReminder).toHaveBeenCalled()

    // Even if Tab B calls tick() before storage event fires, tick() inspects persisted storage first
    usePomodoroStore.getState().startTimer('Race study', 1)
    const stoppedBeforeTick = JSON.stringify({
      state: {
        isRunning: false,
        isPaused: false,
        remainingTime: 1500,
        currentTask: '',
        currentStartRequestKey: null,
        startedAt: null,
        pausedAt: null,
        pausedTotalMs: 0,
        records: usePomodoroStore.getState().records,
      },
      version: 0,
    })
    window.localStorage.setItem(key, stoppedBeforeTick)
    vi.advanceTimersByTime(60 * 1000)
    usePomodoroStore.getState().tick()
    expect(usePomodoroStore.getState().isRunning).toBe(false)
    expect(usePomodoroStore.getState().records).toHaveLength(1)
  })

  it('assigns muted Ink & Paper academic palette colors in getTaskDistribution', () => {
    const legacyNeon = new Set(['#007AFF', '#34C759', '#FF9500', '#AF52DE', '#FF2D55', '#5AC8FA', '#FFCC00', '#FF3B30', '#5856D6', '#00C7BE'])
    for (let i = 0; i < 10; i++) {
      usePomodoroStore.getState().addRecord(`Task ${i}`, 25 - i)
    }
    const dist = usePomodoroStore.getState().getTaskDistribution('all')
    expect(dist).toHaveLength(10)
    expect(new Set(dist.map(d => d.color)).size).toBe(10)
    for (const item of dist) {
      expect(legacyNeon.has(item.color.toUpperCase())).toBe(false)
      expect(item.color).toMatch(/^#[0-9A-Fa-f]{6}$/)
    }
  })

  it('syncs a Coach-started focus timer immediately and stays idempotent on duplicate same-ID calls', () => {
    const invalidateSpy = vi.spyOn(queryClient, 'invalidateQueries')
    const startedAtIso = new Date().toISOString()

    usePomodoroStore.getState().syncStartedFromCoach({
      id: 901,
      task_name: '深入复习操作系统虚拟内存',
      duration: 45,
      task_id: 18,
      started_at: startedAtIso,
    })

    const state = usePomodoroStore.getState()
    expect(state).toMatchObject({
      isRunning: true,
      isPaused: false,
      timerMode: 'focus',
      currentBackendId: 901,
      currentTask: '深入复习操作系统虚拟内存',
      currentTaskId: 18,
      duration: 45,
      focusDuration: 45,
      remainingTime: 45 * 60,
      pausedAt: null,
      pausedTotalMs: 0,
      needsOvertimeConfirm: false,
      backendOnline: true,
      lastSyncError: null,
    })
    expect(state.startedAt).toBe(Date.now())
    expect(reminderMock.setPomodoroReminder).toHaveBeenCalledTimes(1)
    expect(reminderMock.setPomodoroReminder).toHaveBeenCalledWith(expect.objectContaining({
      taskName: '深入复习操作系统虚拟内存',
      mode: 'focus',
    }))
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: qk.pomodoroDaily(7) })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: qk.dayProgress })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['today'] })

    // Advance 30 seconds, tick, and replay the exact same Coach pomodoro event
    const originalStartedAt = state.startedAt
    vi.advanceTimersByTime(30_000)
    usePomodoroStore.getState().tick()
    expect(usePomodoroStore.getState().remainingTime).toBe(45 * 60 - 30)

    usePomodoroStore.getState().syncStartedFromCoach({
      id: 901,
      task_name: '深入复习操作系统虚拟内存',
      duration: 45,
      task_id: 18,
      started_at: startedAtIso,
    })

    expect(usePomodoroStore.getState().remainingTime).toBe(45 * 60 - 30)
    expect(usePomodoroStore.getState().startedAt).toBe(originalStartedAt)
    expect(reminderMock.setPomodoroReminder).toHaveBeenCalledTimes(1)
    invalidateSpy.mockRestore()
  })
})
