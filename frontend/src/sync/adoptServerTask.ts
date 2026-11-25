/** Adopt a task state the server already wrote (starting study, grading).
 *
 * Does NOT queue another HTTP mutation. Never overwrites unsynced edits:
 * those must go through the normal version/CAS conflict handling.
 */
import { db as activeDb, type LocalGoalTask } from '../db/studyDb'
import { goalTasksSyncAdapter } from './adapters/goalTasksSyncAdapter'
import { serverMeta, serverVersion, type ServerEntity } from './syncProtocol'

export async function adoptServerTask(
  server: ServerEntity,
  db = activeDb,
): Promise<boolean> {
  if (!Number.isSafeInteger(server.id) || server.id <= 0 || !serverVersion(server)) {
    return false
  }
  return db.transaction('rw', db.goalTasks, db.opQueue, async () => {
    const local = await db.goalTasks.where('_serverId').equals(server.id).first()
    if (!local || local._syncStatus === 'conflicted') return false
    const pending = await db.opQueue.where({ module: 'goalTasks', localId: local._localId }).count()
    if (pending > 0) return false
    if (typeof local._serverVersion === 'number' && local._serverVersion > serverVersion(server)!) {
      // A previous/faster request's server snapshot must not rewind state.
      return false
    }
    const mapped = goalTasksSyncAdapter.mapServer?.(server) ?? {}
    await db.goalTasks.update(local._localId, {
      ...mapped, ...serverMeta(server),
      _serverId: server.id, _syncStatus: 'synced',
      _syncError: null, _syncFailedAt: null,
    } as Partial<LocalGoalTask>)
    return true
  })
}
