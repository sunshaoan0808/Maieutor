import { apiFetch } from './apiClient'

export interface StudySessionItem {
  task?: import('../sync/syncProtocol').ServerEntity
  session?: StudySessionItem
  ended_session?: { id: number; task_id?: number | null; task_title: string; end_reason: string } | null
  last_active_at?: string | null
  end_reason?: 'evaluated' | 'completed' | 'paused' | 'switched' | 'timeout' | 'task_deleted' | null
  recap?: StudySessionRecap
  id: number
  task_id?: number | null
  chapter_id?: number | null
  session_type?: string | null
  started_at?: string | null
  ended_at?: string | null
  summary?: string | null
  ai_feedback?: string | null
  created_at?: string | null
}

export interface StudySessionRecap {
  minutes: number
  focus_minutes: number
  pomodoros: number
  chat_turns: number
  conversation_id: number | null
  evaluation: { score: number | null; verdict: string | null } | null
  end_reason: string | null
}

export interface CurrentStudySession {
  session: StudySessionItem | null
  task?: { id: number; title: string; chapter_id: number | null; chapter_title: string | null; material_id: number | null; material_title: string | null }
  elapsed_seconds?: number
}

export async function getCurrentStudySession(): Promise<CurrentStudySession> {
  return await apiFetch<CurrentStudySession>('/api/study-sessions/current')
}

export async function heartbeatStudySession(sessionId: number): Promise<void> {
  await apiFetch(`/api/study-sessions/${sessionId}/heartbeat`, { method: 'POST' })
}

export async function startStudySession(
  taskId: number, sessionType = 'new_learning',
  source: 'today' | 'materials' | 'goals' | 'plans' | 'focus' = 'goals',
): Promise<StudySessionItem | null> {
  try {
    return await apiFetch<StudySessionItem>('/api/study-sessions/start', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ task_id: taskId, session_type: sessionType, source }),
    })
  } catch {
    return null
  }
}

export async function completeStudySession(
  sessionId: number,
  data?: { summary?: string; ai_feedback?: string; mark_task_completed?: boolean; reason?: 'paused' | 'completed' }
): Promise<StudySessionItem | null> {
  try {
    return await apiFetch<StudySessionItem>(`/api/study-sessions/${sessionId}/complete`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data || {}),
    })
  } catch {
    return null
  }
}

export async function listTaskSessions(taskId: number): Promise<StudySessionItem[]> {
  try {
    return await apiFetch<StudySessionItem[]>(`/api/study-sessions/task/${taskId}`)
  } catch {
    return []
  }
}

export async function listActiveStudySessions(taskId?: number): Promise<StudySessionItem[]> {
  const qs = taskId !== undefined ? `?task_id=${taskId}` : ''
  try {
    return await apiFetch<StudySessionItem[]>(`/api/study-sessions/active${qs}`)
  } catch {
    return []
  }
}
