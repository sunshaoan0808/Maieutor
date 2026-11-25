import 'fake-indexeddb/auto'
import Dexie from 'dexie'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { db, closeStudyDatabase, openStudyDatabase, type LocalGoalTask } from '../db/studyDb'
import { setApiSessionUser } from '../services/sessionScope'
import { adoptServerTask } from './adoptServerTask'

const identity = { id: 4001, created_at: '2026-10-14T01:00:00Z' }
function localTask(): LocalGoalTask {
  return {
    _localId: 'local-task-1',
    _serverId: 35, _serverVersion: 1,
    _syncStatus: 'synced', _syncError: null, _syncFailedAt: null,
    _updatedAt: '2026-10-14T01:00:00Z', _lastSyncedAt: null,
    _localRevision: 0, _conflictAt: null, _conflictServerData: null,
    _localGoalId: null, goal_id: 12, parent_task_id: null,
    chapter_id: 8, chapter_title: 'Chapter 1',
    title: 'Read chapter', description: null, task_type: 'learn',
    planned_date: '2026-10-14', status: 'pending', completed_at: null,
    created_at: '2026-10-14T00:00:00Z',
  }
}
function serverTask() {
  return {
    id: 35, goal_id: 12, chapter_id: 8, chapter_title: 'Chapter 1',
    title: 'Read chapter', description: null, task_type: 'learn',
    planned_date: '2026-10-14', status: 'in_progress',
    sync_version: 2, updated_at: '2026-10-14T01:02:00Z',
    created_at: '2026-10-14T00:00:00Z', completed_at: null,
  }
}

beforeEach(async () => {
  setApiSessionUser(identity.id)
  await openStudyDatabase(identity)
  await db.goalTasks.add(localTask())
})
afterEach(async () => {
  setApiSessionUser(null)
  closeStudyDatabase()
  for (const name of await Dexie.getDatabaseNames()) await Dexie.delete(name)
  vi.restoreAllMocks()
})

it('adopts start-study server version directly without enqueuing an update', async () => {
  const adopted = await adoptServerTask(serverTask())
  expect(adopted).toBe(true)
  expect((await db.goalTasks.get('local-task-1'))?.status).toBe('in_progress')
  expect((await db.goalTasks.get('local-task-1'))?._serverVersion).toBe(2)
  expect(await db.opQueue.count()).toBe(0)
})

it('adopts evaluated completion and preserves authoritative sync metadata', async () => {
  const completion = { ...serverTask(), status: 'completed',
    sync_version: 3, completed_at: '2026-10-14T01:10:00Z' }
  expect(await adoptServerTask(completion)).toBe(true)
  const current = await db.goalTasks.get('local-task-1')
  expect(current?._serverVersion).toBe(3)
  expect(current?.completed_at).toBe('2026-10-14T01:10:00.000Z')
  expect(current?._syncStatus).toBe('synced')
  expect(await db.opQueue.count()).toBe(0)
})

it('never overwrites pending local edits with an unrelated server-side version', async () => {
  await db.goalTasks.update('local-task-1', { title: 'My unsynced edit', _syncStatus: 'pending_update' })
  await db.opQueue.add({
    module: 'goalTasks', localId: 'local-task-1', opType: 'update',
    payload: '{"title":"My unsynced edit"}', createdAt: '2026-10-14T01:05:00Z',
  })
  expect(await adoptServerTask({ ...serverTask(), status: 'completed' })).toBe(false)
  const local = await db.goalTasks.get('local-task-1')
  expect(local?.title).toBe('My unsynced edit')
  expect(local?._serverVersion).toBe(1)
  expect(await db.opQueue.count()).toBe(1)
})

it('never rewinds the local record when a late response contains an older version', async () => {
  await db.goalTasks.update('local-task-1', {
    _serverVersion: 5, status: 'completed',
  })
  expect(await adoptServerTask(serverTask())).toBe(false)
  expect((await db.goalTasks.get('local-task-1'))?.status).toBe('completed')
  expect((await db.goalTasks.get('local-task-1'))?._serverVersion).toBe(5)
})

it('ignores unknown tasks or server responses without versions', async () => {
  expect(await adoptServerTask({ ...serverTask(), id: 9001 })).toBe(false)
  expect(await adoptServerTask({ ...serverTask(), sync_version: undefined })).toBe(false)
  expect(await db.opQueue.count()).toBe(0)
})
