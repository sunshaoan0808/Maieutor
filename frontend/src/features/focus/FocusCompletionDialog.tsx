import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'
import { Button, Dialog, Notice, toast } from '../../ui'
import { notifyTaskCompleted } from '../../services/dailyFeedbackApi'
import { getLocale } from '../../i18n'
import { qk } from '../../app/queryClient'
import { getGoalTask, updateGoalTask, type GoalTaskItem } from '../../services/goalApi'
import { completeStudySession } from '../../services/studySessionApi'
import { adoptServerTask } from '../../sync/adoptServerTask'
import { syncEngine } from '../../sync/SyncEngine'
import type { OfflineGoalTaskItem } from '../../hooks/useOfflineGoalTasks'
import type { ServerEntity } from '../../sync/syncProtocol'
import { usePomodoroStore, type PomodoroRecord } from '../../stores/pomodoroStore'
import { EvalDialog } from '../learning/EvalDialog'
import { prepareFocusSound } from './focusFeedback'

function evaluationTask(task: GoalTaskItem): OfflineGoalTaskItem {
  return {
    _localId: `focus-task-${task.id}`, _serverId: task.id, _serverVersion: task.sync_version ?? undefined, _syncStatus: 'synced',
    _localGoalId: null, goal_id: task.goal_id, parent_task_id: task.parent_task_id ?? null,
    chapter_id: task.chapter_id ?? null, chapter_title: task.chapter_title ?? null,
    title: task.title, description: task.description ?? null, task_type: task.task_type ?? null,
    planned_date: task.planned_date ?? null, status: task.status,
    completed_at: task.completed_at ?? null, created_at: null, updated_at: '',
  }
}

export function FocusCompletionDialog({ record }: { record: PomodoroRecord }) {
  const en = getLocale() === 'en-US'
  const qc = useQueryClient()
  const navigate = useNavigate()
  const st = usePomodoroStore()
  const [evaluating, setEvaluating] = useState(false)
  const [evaluated, setEvaluated] = useState(false)
  const [busy, setBusy] = useState(false)
  const task = useQuery({ queryKey: ['focus', 'task', record.taskId], queryFn: () => getGoalTask(record.taskId!), enabled: !!record.taskId })
  const learning = !!task.data && ['learn', 'practice', 'summarize'].includes(task.data.task_type ?? '')
  const stats = st.getStats()
  const refresh = async () => {
    await Promise.all([
      qc.invalidateQueries({ queryKey: qk.currentStudySession }),
      qc.invalidateQueries({ queryKey: qk.goals }),
      qc.invalidateQueries({ queryKey: ['focus', 'task'] }),
      qc.invalidateQueries({ queryKey: ['today'] }),
    ])
  }
  const markDone = async () => {
    if (!record.taskId || busy) return
    setBusy(true)
    try {
      const result = record.studySessionId
        ? await completeStudySession(record.studySessionId, { reason: 'completed', mark_task_completed: true })
        : null
      if (record.studySessionId && !result) throw new Error(en ? 'Could not finish this learning session. Please retry.' : '暂时无法结束这段学习，请重试。')
      let serverTask = result?.task
      // A switched/expired session is immutable. The explicit task action can
      // still finish its original task without touching the new active session.
      if (!serverTask || serverTask.status !== 'completed') {
        serverTask = await updateGoalTask(record.taskId, { status: 'completed' }) as ServerEntity | null ?? undefined
      }
      if (!serverTask) throw new Error(en ? 'Could not mark the task done' : '任务完成失败')
      if (!await adoptServerTask(serverTask)) void syncEngine.syncAll()
      await refresh()
      if (result?.task?.status === 'completed') notifyTaskCompleted()
      st.dismissCompletion()
      toast.success(en ? 'Task completed' : '任务已完成')
    } catch (error) {
      toast.error(error instanceof Error ? error.message : (en ? 'Please retry' : '请重试'))
      throw error
    } finally { setBusy(false) }
  }
  const keepFocusing = () => {
    st.dismissCompletion()
    if (st.isRunning || st.isPaused) return
    prepareFocusSound()
    st.startTimer(record.taskName, record.plannedDuration ?? 25, task.data?.status === 'completed' ? undefined : record.taskId)
  }
  const askCoach = () => {
    const draft = en
      ? `I just focused for ${record.duration} minutes on “${record.taskName}”. Use three questions to check what I learned.`
      : `我刚专注了 ${record.duration} 分钟学「${record.taskName}」，用 3 个问题帮我检查一下。`
    st.dismissCompletion()
    navigate('/?' + new URLSearchParams({ draft }).toString())
  }
  return <>
    <Dialog open={!evaluating} onOpenChange={open => { if (!open && !busy) st.dismissCompletion() }}
      title={en ? `${record.duration}-minute focus done` : `完成 ${record.duration} 分钟专注`} description={record.taskName} width={36}>
      <p data-feedback="result">{en ? `Focused for ${record.duration} min` : `这次专注了 ${record.duration} 分钟`}</p>
      <p data-feedback="change">{en ? `#${stats.todayCount} today · ${stats.todayMinutes} min total` : `今天第 ${stats.todayCount} 个 · 今天共 ${stats.todayMinutes} 分钟`}</p>
      {record.taskId && task.isError && <Notice tone="warning">{en ? 'Could not load the linked task. You can retry.' : '关联任务暂时无法读取，可重试。'} <Button onClick={() => void task.refetch()}>{en ? 'Retry' : '重试'}</Button></Notice>}
      <div data-feedback="next" style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
        {learning && task.data?.status !== 'completed' && <Button variant="primary" onClick={() => setEvaluating(true)}>{en ? 'Explain what you learned' : '讲讲学到了什么'}</Button>}
        {record.taskId && task.data?.status !== 'completed' && <Button loading={busy} disabled={!task.data} onClick={() => void markDone().catch(() => undefined)}>{en ? 'Mark task done' : '标记任务完成'}</Button>}
        {!record.taskId && <Button variant="primary" onClick={askCoach}>{en ? 'Ask the coach to check what I learned' : '问教练：帮我检查一下刚学的'}</Button>}
        <Button disabled={st.isRunning || st.isPaused} onClick={() => { st.dismissCompletion(); st.startBreakTimer(5) }}>{en ? 'Take a 5-minute break' : '休息 5 分钟'}</Button>
        <Button disabled={st.isRunning || st.isPaused} onClick={keepFocusing}>{en ? 'Keep focusing' : '继续专注'}</Button>
      </div>
    </Dialog>
    <EvalDialog open={evaluating} onOpenChange={open => {
      setEvaluating(open)
      if (!open && evaluated) st.dismissCompletion()
    }} task={task.data ? evaluationTask(task.data) : null} studySessionId={record.studySessionId ?? undefined}
      onEvaluated={async () => { setEvaluated(true); await refresh() }} onSkip={markDone} />
  </>
}
