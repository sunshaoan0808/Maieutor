import 'fake-indexeddb/auto'
import Dexie from 'dexie'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { db, openStudyDatabase, closeStudyDatabase } from '../db/studyDb'
import { setApiSessionUser } from '../services/sessionScope'
import { SyncEngine } from './SyncEngine'
import { enqueueOperation, saveLocalOperation } from './enqueueOperation'
import { notesSyncAdapter } from './adapters/notesSyncAdapter'

let engine: SyncEngine
const local = (id: string) => ({
  _localId: id, _serverId: 42, _serverVersion: 1, _syncStatus: 'pending_update',
  _updatedAt: '2026-09-12T12:00:00Z', title: '本机修改', content: '保留内容',
})
beforeEach(async () => {
  await openStudyDatabase({ id: 991, created_at: '2026-09-12T00:00:00Z' })
  setApiSessionUser(991)
  window.dispatchEvent(new Event('online'))
  engine = new SyncEngine()
})
afterEach(async () => {
  engine.stop(); setApiSessionUser(null); closeStudyDatabase()
  for (const name of await Dexie.getDatabaseNames()) await Dexie.delete(name)
  vi.restoreAllMocks()
})

describe('SyncEngine', () => {
  it('pauses the five-minute pull timer while hidden and syncs immediately when visible', async () => {
    const visibility = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden')
    const interval = vi.spyOn(window, 'setInterval')
    const clearInterval = vi.spyOn(window, 'clearInterval')
    const pullAll = vi.fn(async () => {})
    engine.registerAdapter({
      module: 'notes', pullAll,
      pushCreate: vi.fn(), pushUpdate: vi.fn(), pushDelete: vi.fn(),
    })
    engine.start()
    expect(pullAll).toHaveBeenCalledTimes(0)
    expect(interval).not.toHaveBeenCalled()
    visibility.mockReturnValue('visible')
    document.dispatchEvent(new Event('visibilitychange'))
    await engine.syncAll()
    expect(pullAll.mock.calls.length).toBeGreaterThan(0)
    expect(interval).toHaveBeenCalledWith(expect.any(Function), 300_000)
    visibility.mockReturnValue('hidden')
    document.dispatchEvent(new Event('visibilitychange'))
    expect(clearInterval).toHaveBeenCalled()
    const countWhenHidden = pullAll.mock.calls.length
    await new Promise(resolve => setTimeout(resolve, 20))
    expect(pullAll.mock.calls.length).toBe(countWhenHidden)
    visibility.mockRestore()
    interval.mockRestore()
    clearInterval.mockRestore()
  })

  it('sends local queued edits for immediate sync even in a hidden tab', async () => {
    const visibility = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden')
    let notified!: () => void
    const received = new Promise<void>(resolve => { notified = resolve })
    const pullAll = vi.fn(async () => { notified() })
    engine.registerAdapter({
      module: 'notes', pullAll,
      pushCreate: vi.fn(), pushUpdate: vi.fn(), pushDelete: vi.fn(async () => {}),
    })
    engine.start()
    await db.table('notes').put(local('hidden-write'))
    await enqueueOperation('notes', 'delete', 'hidden-write')
    await received
    expect(pullAll).toHaveBeenCalled()
    visibility.mockRestore()
  })


  it('drains a follow-up request made during an active queue pass', async () => {
    await db.table('notes').put(local('first'))
    await enqueueOperation('notes', 'delete', 'first')
    let release!: () => void
    let started!: () => void
    const ready = new Promise<void>(resolve => { started = resolve })
    const wait = new Promise<void>(resolve => { release = resolve })
    const adapter = {
      module: 'notes' as const, pullAll: vi.fn(async () => {}),
      pushCreate: vi.fn(async () => {}), pushUpdate: vi.fn(async () => {}),
      pushDelete: vi.fn(async () => { started(); await wait }),
    }
    engine.registerAdapter(adapter); engine.start(); await ready
    await db.table('notes').put(local('second'))
    await enqueueOperation('notes', 'delete', 'second')
    const followUp = engine.syncAll(); release(); await followUp
    expect(adapter.pushDelete).toHaveBeenCalledTimes(2)
    expect(adapter.pullAll).toHaveBeenCalledTimes(2)
    expect(await db.opQueue.count()).toBe(0)
  })

  it('keeps the queue and both versions on a server CAS conflict', async () => {
    await db.table('notes').put(local('first'))
    await enqueueOperation('notes', 'update', 'first', { title: '本机修改' })
    const adapter = {
      module: 'notes' as const, pullAll: vi.fn(async () => {}),
      pushCreate: vi.fn(async () => {}), pushDelete: vi.fn(async () => {}),
      pushUpdate: vi.fn(async () => { throw Object.assign(new Error('资源已变化'), { status: 409, code: 'SYNC_CONFLICT' }) }),
      getServerData: vi.fn(async () => ({ id: 42, sync_version: 2, title: '云端修改' })),
    }
    engine.registerAdapter(adapter); engine.start(); await engine.syncAll()
    expect(adapter.pushUpdate).toHaveBeenCalledTimes(1)
    const record = await db.notes.get('first')
    expect(record?._syncStatus).toBe('conflicted')
    expect(record?.title).toBe('本机修改')
    expect(record?._conflictServerData).toContain('云端修改')
    expect(await db.opQueue.count()).toBe(1)
    expect(engine.getSnapshot().conflictCount).toBe(1)
  })

  it.each([401, 403])('does not mark operations failed on HTTP %i and stops the sync round immediately', async (status) => {
    await db.table('notes').put(local('auth-op'))
    await enqueueOperation('notes', 'update', 'auth-op', { title: '待重试' })
    const pullAll = vi.fn(async () => {})
    const pushUpdate = vi.fn(async () => {
      throw Object.assign(new Error('登录状态已失效'), { status })
    })
    engine.registerAdapter({
      module: 'notes', pullAll,
      pushCreate: vi.fn(async () => {}), pushDelete: vi.fn(async () => {}), pushUpdate,
    })
    engine.start()
    await engine.syncAll()

    expect(pushUpdate).toHaveBeenCalledTimes(1)
    expect(pullAll).not.toHaveBeenCalled()
    const queued = await db.opQueue.toArray()
    expect(queued).toHaveLength(1)
    expect(queued[0].failedAt).toBeFalsy()
    expect((await db.notes.get('auth-op'))?._syncStatus).toBe('pending_update')
  })

  it('preserves retryFailed when syncAll({ retryFailed: true }) queues behind an active sync', async () => {
    await db.table('notes').put(local('first'))
    await db.table('notes').put(local('failed-op'))
    await enqueueOperation('notes', 'delete', 'first')
    await enqueueOperation('notes', 'update', 'failed-op', { title: '重试内容' })
    const failedRow = (await db.opQueue.where({ module: 'notes', localId: 'failed-op' }).first())!
    await db.opQueue.update(failedRow.id!, { failedAt: '2026-09-12T12:00:00Z', lastError: 'old error' })

    let release!: () => void
    let started!: () => void
    const ready = new Promise<void>(resolve => { started = resolve })
    const wait = new Promise<void>(resolve => { release = resolve })
    const pushUpdate = vi.fn(async () => ({ server: { id: 42, sync_version: 2, title: '重试内容' } }))
    const adapter = {
      module: 'notes' as const,
      pullAll: vi.fn(async () => {}),
      pushCreate: vi.fn(async () => {}),
      pushUpdate,
      pushDelete: vi.fn(async () => { started(); await wait }),
    }
    engine.registerAdapter(adapter)
    engine.start()
    await ready

    // Queue a manual retry AND a plain sync while the first pass is in flight
    const retryRun = engine.syncAll({ retryFailed: true })
    const plainRun = engine.syncAll()
    release()
    await Promise.all([retryRun, plainRun])

    expect(pushUpdate).toHaveBeenCalledTimes(1)
    expect(await db.opQueue.count()).toBe(0)
  })

  it('skips child goalTasks with deferred parent dependency without backoff or failure marking', async () => {
    await saveLocalOperation('goals', 'create', 'g-offline', {
      _localId: 'g-offline', _serverId: null, _syncStatus: 'pending_create', _updatedAt: '2026-09-12T12:00:00Z',
      _lastSyncedAt: null, _conflictAt: null, _conflictServerData: null,
      title: '离线目标', description: null, target_level: null, deadline: null, status: 'active',
      material_id: null, material_title: null, created_at: '2026-09-12T12:00:00Z',
    })
    await saveLocalOperation('goalTasks', 'create', 't-offline', {
      _localId: 't-offline', _serverId: null, _syncStatus: 'pending_create', _updatedAt: '2026-09-12T12:00:00Z',
      _lastSyncedAt: null, _conflictAt: null, _conflictServerData: null,
      goal_id: null, _localGoalId: 'g-offline', parent_task_id: null, chapter_id: null, chapter_title: null,
      title: '子任务', description: null, task_type: 'learn', planned_date: null, status: 'pending',
      completed_at: null, created_at: '2026-09-12T12:00:00Z',
    })

    let failGoal = true
    const pushGoalCreate = vi.fn(async () => {
      if (failGoal) throw Object.assign(new Error('校验失败'), { status: 400 })
      return { server: { id: 77, sync_version: 1, title: '离线目标' } }
    })
    const pushTaskCreate = vi.fn(async (op: { parentServerId?: number | null }) => {
      expect(op.parentServerId).toBe(77)
      return { server: { id: 88, sync_version: 1, goal_id: 77, title: '子任务' } }
    })

    engine.registerAdapter({
      module: 'goals', pullAll: vi.fn(async () => {}),
      pushCreate: pushGoalCreate, pushUpdate: vi.fn(async () => {}), pushDelete: vi.fn(async () => {}),
    })
    engine.registerAdapter({
      module: 'goalTasks', pullAll: vi.fn(async () => {}),
      pushCreate: pushTaskCreate, pushUpdate: vi.fn(async () => {}), pushDelete: vi.fn(async () => {}),
    })

    const timeoutSpy = vi.spyOn(globalThis, 'setTimeout')
    engine.start()
    await engine.syncAll()

    expect(pushGoalCreate).toHaveBeenCalledTimes(1)
    expect(pushTaskCreate).not.toHaveBeenCalled()
    const goalOp = (await db.opQueue.where({ module: 'goals', localId: 'g-offline' }).first())!
    const taskOp = (await db.opQueue.where({ module: 'goalTasks', localId: 't-offline' }).first())!
    expect(goalOp.failedAt).toBeTruthy()
    expect(taskOp.failedAt).toBeFalsy()
    expect(taskOp.attempts ?? 0).toBe(0)
    expect((await db.goalTasks.get('t-offline'))?._syncStatus).toBe('pending_create')
    // No retry backoff timers (1000ms+) should have been scheduled for the deferred child task
    expect(timeoutSpy.mock.calls.some(([, delay]) => typeof delay === 'number' && delay >= 1000)).toBe(false)

    // Once the parent goal succeeds on retry, the child task automatically syncs in the same pass
    failGoal = false
    await engine.syncAll({ retryFailed: true })
    expect(pushTaskCreate).toHaveBeenCalledTimes(1)
    expect(await db.opQueue.count()).toBe(0)
    expect((await db.goalTasks.get('t-offline'))?.goal_id).toBe(77)
  })

  it('caches /api/sync/capabilities within a session and clears the cache on stop()', async () => {
    let capabilityCalls = 0
    let nextId = 100
    vi.stubGlobal('fetch', vi.fn(async (url: string, options?: RequestInit) => {
      if (url === '/api/sync/capabilities') {
        capabilityCalls++
        return new Response(JSON.stringify({ protocol_version: 1 }))
      }
      if (options?.method === 'POST') {
        const body = JSON.parse(String(options.body))
        return new Response(JSON.stringify({ id: ++nextId, sync_version: 1, title: body.title, content: body.content }))
      }
      return new Response('[]')
    }))

    await saveLocalOperation('notes', 'create', 'n-a', {
      ...local('n-a'), _serverId: null, _serverVersion: null, _syncStatus: 'pending_create',
      _lastSyncedAt: null, _conflictAt: null, _conflictServerData: null,
      note_type: 'general', material_id: null, chapter_id: null, tags: '[]', links: '[]', created_at: '2026-09-12T12:00:00Z',
    })
    await saveLocalOperation('notes', 'create', 'n-b', {
      ...local('n-b'), _serverId: null, _serverVersion: null, _syncStatus: 'pending_create',
      _lastSyncedAt: null, _conflictAt: null, _conflictServerData: null,
      note_type: 'general', material_id: null, chapter_id: null, tags: '[]', links: '[]', created_at: '2026-09-12T12:00:00Z',
    })

    engine.registerAdapter(notesSyncAdapter)
    engine.start()
    await engine.syncAll()
    expect(capabilityCalls).toBe(1)

    engine.stop()
    await saveLocalOperation('notes', 'create', 'n-c', {
      ...local('n-c'), _serverId: null, _serverVersion: null, _syncStatus: 'pending_create',
      _lastSyncedAt: null, _conflictAt: null, _conflictServerData: null,
      note_type: 'general', material_id: null, chapter_id: null, tags: '[]', links: '[]', created_at: '2026-09-12T12:00:00Z',
    })
    engine.start()
    await engine.syncAll()
    expect(capabilityCalls).toBe(2)
    vi.unstubAllGlobals()
  })
})


describe('daily completion feedback after offline sync', () => {
  it.each(['completed', 'pending'])('waits for acknowledged server status %s', async status => {
    const listener = vi.fn()
    window.addEventListener('learning:task-completed', listener)
    let release!: () => void
    let started!: () => void
    const ready = new Promise<void>(resolve => { started = resolve })
    const wait = new Promise<void>(resolve => { release = resolve })
    await db.table('goalTasks').put({ ...local('daily-feedback'), status: 'completed', goal_id: 5 })
    await enqueueOperation('goalTasks', 'update', 'daily-feedback')
    engine.registerAdapter({
      module: 'goalTasks', pullAll: vi.fn(async () => {}),
      pushCreate: vi.fn(), pushDelete: vi.fn(),
      pushUpdate: vi.fn(async () => {
        started(); await wait
        return { server: { id: 42, sync_version: 2, status } }
      }),
    })
    try {
      engine.start()
      await ready
      expect(listener).not.toHaveBeenCalled()
      const finished = engine.syncAll()
      release()
      await finished
      expect(listener).toHaveBeenCalledTimes(status === 'completed' ? 1 : 0)
    } finally {
      release()
      window.removeEventListener('learning:task-completed', listener)
    }
  })
})
