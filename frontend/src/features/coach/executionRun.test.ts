import { describe, expect, it } from 'vitest'
import { applyExecutionEvent, interruptExecutionRun, mergeToolExecutionStep } from './executionRun'
import type { AgentExecutionEvent } from '../../services/chatApi'

const event = (type: AgentExecutionEvent['type'], seq: number, run_id = 'run-1'): AgentExecutionEvent => ({
  type, run_id, seq, event_id: `${run_id}:${seq}`, timestamp: '2026-11-17T00:00:00Z',
})

describe('Stage E run lifecycle', () => {
  it('accepts ordered events once and never confuses confirmation with a write', () => {
    let state = applyExecutionEvent(undefined, event('run_started', 1))
    expect(state.status).toBe('running')
    state = applyExecutionEvent(state, { ...event('phase_started', 2), phase: 'tool_execution' })
    expect(state.phase).toBe('tool_execution')
    state = applyExecutionEvent(state, { ...event('confirmation_required', 3), draft_id: 12 })
    expect(state.needsConfirmation).toBe(true)
    expect(state.status).toBe('running')
    state = applyExecutionEvent(state, event('run_completed', 4))
    expect(state.status).toBe('completed')
    const duplicate = applyExecutionEvent(state, event('run_started', 1))
    expect(duplicate).toBe(state)
    expect(applyExecutionEvent(state, event('run_failed', 5, 'other-run'))).toBe(state)
  })

  it('marks a disconnected active run interrupted, not completed', () => {
    const state = applyExecutionEvent(undefined, event('run_started', 1))
    expect(interruptExecutionRun(state)?.status).toBe('interrupted')
    expect(interruptExecutionRun(applyExecutionEvent(state, event('run_completed', 2)))?.status).toBe('completed')
  })
})

describe('Stage E tool steps', () => {
  it('deduplicates events and merges completed step once', () => {
    const start = { type: 'tool_call_started', call_id: 'abc', tool: 'search_notes', seq: 2, round: 1 }
    const begun = mergeToolExecutionStep([], start)
    expect(begun[0].status).toBe('running')
    expect(mergeToolExecutionStep(begun, start)).toBe(begun)
    const finished = mergeToolExecutionStep(begun, {
      type: 'tool_call_finished', call_id: 'abc', tool: 'search_notes', seq: 3,
      status: 'ok', duration_ms: 7, summary: '1 result',
    })
    expect(finished).toHaveLength(1)
    expect(finished[0].status).toBe('ok')
    expect(finished[0].duration_ms).toBe(7)
    expect(mergeToolExecutionStep(finished, start)).toBe(finished)
  })

  it('retains failed steps and tolerates a finish without start', () => {
    const failed = mergeToolExecutionStep([], {
      type: 'tool_call_failed', call_id: 'f', tool: 'web_search', seq: 2, status: 'error',
    })
    expect(failed[0].status).toBe('error')
  })
})
