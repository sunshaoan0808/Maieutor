import type { OfflineGoalTaskItem } from '../../hooks/useOfflineGoalTasks'
import type { GoalTaskItem } from '../../services/goalApi'

export function requiresTaskEvaluation(task: { task_type?: string | null; pilot_gate?: boolean }): boolean {
  if (task.pilot_gate) return true
  return task.task_type !== 'milestone' && task.task_type !== 'review'
}

/** A direct completion hit the server-side solder pilot gate. */
export function isPilotGateError(error: unknown): boolean {
  const detail = (error as { detail?: unknown } | null)?.detail
  const message = [
    error instanceof Error ? error.message : '',
    typeof detail === 'string' ? detail : '',
  ].join(' ')
  return /试点任务需先通过\s*80\s*分验收/.test(message)
}

/** An owned HTTP task can be evaluated before the offline mirror finishes pulling. */
export function asEvaluationTask(task: GoalTaskItem & { sync_version?: number | null }): OfflineGoalTaskItem {
  return {
    _serverVersion: task.sync_version ?? undefined,
    _localId: 'server:' + task.id, _serverId: task.id, _syncStatus: 'synced',
    goal_id: task.goal_id, _localGoalId: null, parent_task_id: task.parent_task_id ?? null,
    chapter_id: task.chapter_id ?? null, chapter_title: task.chapter_title ?? null,
    title: task.title, description: task.description ?? null, task_type: task.task_type ?? null,
    planned_date: task.planned_date ?? null, status: task.status, completed_at: task.completed_at ?? null,
    created_at: null, updated_at: '',
  }
}
