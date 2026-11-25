import type { AgentExecutionEvent, ToolProcessEntry } from '../../services/chatApi'

/** Public execution metadata only: no private chain-of-thought or tool arguments. */
export interface ExecutionRunState {
  runId: string
  lastSeq: number
  status: 'running' | 'completed' | 'failed' | 'interrupted'
  phase?: 'tool_execution'
  needsConfirmation: boolean
  startedAt?: string
  finishedAt?: string
}

export function applyExecutionEvent(
  previous: ExecutionRunState | undefined, event: AgentExecutionEvent,
): ExecutionRunState {
  if (!event.run_id || !Number.isSafeInteger(event.seq) || event.seq < 1) {
    return previous ?? { runId: '', lastSeq: 0, status: 'running', needsConfirmation: false }
  }
  if (previous?.runId === event.run_id && event.seq <= previous.lastSeq) return previous
  if (previous && previous.runId !== event.run_id && event.type !== 'run_started') return previous
  const next: ExecutionRunState = previous?.runId === event.run_id
    ? { ...previous, lastSeq: event.seq }
    : { runId: event.run_id, lastSeq: event.seq, status: 'running', needsConfirmation: false }
  switch (event.type) {
    case 'run_started':
      next.status = 'running'
      next.startedAt = event.timestamp
      break
    case 'phase_started':
      if (event.phase === 'tool_execution') next.phase = 'tool_execution'
      break
    case 'confirmation_required':
      next.needsConfirmation = true
      break
    case 'run_completed':
      next.status = 'completed'
      next.finishedAt = event.timestamp
      break
    case 'run_failed':
      next.status = 'failed'
      next.finishedAt = event.timestamp
      break
    case 'run_cancelled':
      next.status = 'interrupted'
      next.finishedAt = event.timestamp
      break
  }
  return next
}

export function interruptExecutionRun(
  current: ExecutionRunState | undefined,
): ExecutionRunState | undefined {
  return current?.status === 'running' ? { ...current, status: 'interrupted' } : current
}

export function mergeToolExecutionStep(
  current: ToolProcessEntry[],
  event: ToolProcessEntry & { type: string },
): ToolProcessEntry[] {
  if (!['tool_call_started', 'tool_call_finished', 'tool_call_failed'].includes(event.type)) return current
  const id = event.call_id
  if (!id) return current
  const index = current.findIndex(step => step.call_id === id)
  if (index >= 0) {
    const before = current[index]
    if (typeof before.seq === 'number' && typeof event.seq === 'number' && event.seq <= before.seq) return current
    if (event.type === 'tool_call_started' && (before.status === 'ok' || before.status === 'error')) return current
    const after = [...current]
    after[index] = {
      ...before, ...event,
      status: event.type === 'tool_call_started' ? 'running'
        : event.type === 'tool_call_failed' ? 'error' : event.status ?? 'ok',
    }
    return after
  }
  return [...current, {
    ...event,
    status: event.type === 'tool_call_started' ? 'running'
      : event.type === 'tool_call_failed' ? 'error' : event.status ?? 'ok',
  }]
}
