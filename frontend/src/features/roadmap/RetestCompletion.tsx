import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { qk } from '../../app/queryClient'
import { tr } from '../../i18n'
import { getApiErrorMessage } from '../../services/apiClient'
import { getGoalTask, updateGoalTask } from '../../services/goalApi'
import { useAuthStore } from '../../stores/authStore'
import { Button } from '../../ui'
import s from './goalOutcome.module.css'

export function RetestCompletion({ taskId, goalId }: { taskId: number; goalId: number }) {
  const owner = useAuthStore(state => state.user?.id)
  const qc = useQueryClient()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const queryKey = ['retest-original-task', owner, goalId, taskId]
  const query = useQuery({
    queryKey, queryFn: () => getGoalTask(taskId), enabled: owner != null,
    retry: false, gcTime: 0, staleTime: 0, refetchOnWindowFocus: false,
  })
  const task = query.data
  if (owner == null) return null
  if (query.isError || query.isPaused) return <div role="alert">
    {getApiErrorMessage(query.error, '原任务暂时无法读取。')}
    <Button size="sm" onClick={() => void query.refetch()}>{tr('重试')}</Button>
  </div>
  if (!query.isFetchedAfterMount) return <p role="status">{tr('正在读取原任务…')}</p>
  if (task?.id !== taskId || task.goal_id !== goalId) return null
  if (task.status === 'completed') return <p role="status">{tr('原任务已完成')} · {task.title}</p>
  const version = task.sync_version
  if (!['pending', 'in_progress'].includes(task.status) || version == null || !Number.isSafeInteger(version) || version < 1) return null

  async function complete(syncVersion: number) {
    setBusy(true)
    setError('')
    try {
      const result = await updateGoalTask(taskId, { status: 'completed' }, syncVersion)
      if (result?.id !== taskId || result.goal_id !== goalId || result.status !== 'completed') {
        throw new Error(tr('未能确认原任务已完成，请重试。'))
      }
      qc.setQueryData(queryKey, result)
      for (const key of [qk.goals, qk.dashboard, qk.goalContext(), qk.goalContext(goalId),
        ['goal-tasks', goalId], ['focus', 'task', taskId], ['learner'],
        ['today', 'goalTasks', goalId], ['today', 'primary-action', owner], ['coach', 'focus', owner],
        ['auto-daily-handoff', owner], ['learning-roadmap'], ['task-practice', owner, taskId]]) {
        void qc.invalidateQueries({ queryKey: key })
      }
    } catch (cause) {
      setError(getApiErrorMessage(cause, '原任务未完成，请重试。'))
      // Refresh the version after a conflict, but never retry the write automatically.
      await query.refetch()
    } finally { setBusy(false) }
  }

  return <div>
    <div className={s.remedy}>
      <span>{task.title}</span>
      <Button size="sm" disabled={busy || query.isFetching} onClick={() => void complete(version)}>{tr('完成原任务')}</Button>
    </div>
    {error && <p role="alert" className={s.error}>{error}</p>}
  </div>
}
