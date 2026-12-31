import { describe, expect, it } from 'vitest'
import { asEvaluationTask, isPilotGateError, requiresTaskEvaluation } from './taskEvaluation'

describe('shared completion evaluation contract', () => {
  it('requires evaluation for learning, practice, summary and unknown tasks', () => {
    for (const task_type of ['learn', 'practice', 'summarize', null, undefined]) {
      expect(requiresTaskEvaluation({ task_type })).toBe(true)
    }
  })
  it('keeps review and milestone task completion separate from evaluation', () => {
    expect(requiresTaskEvaluation({ task_type: 'review' })).toBe(false)
    expect(requiresTaskEvaluation({ task_type: 'milestone' })).toBe(false)
  })
  it('always evaluates pilot-gated tasks, including milestone and review types', () => {
    expect(requiresTaskEvaluation({ task_type: 'review', pilot_gate: true })).toBe(true)
    expect(requiresTaskEvaluation({ task_type: 'milestone', pilot_gate: true })).toBe(true)
  })
  it('recognizes the pilot 409 by message or preserved server detail', () => {
    expect(isPilotGateError(new Error('试点任务需先通过 80 分验收，不能直接完成'))).toBe(true)
    expect(isPilotGateError({ detail: '试点任务需先通过 80 分验收，不能直接完成' })).toBe(true)
    expect(isPilotGateError(new Error('Concurrent update conflict'))).toBe(false)
  })
  it('preserves server identity and version for today tasks before offline pull finishes', () => {
    const task = asEvaluationTask({ id: 17, goal_id: 2, title: 'Vectors', status: 'pending',
      sync_version: 4, chapter_id: 8, task_type: 'learn' })
    expect(task._serverId).toBe(17)
    expect(task._serverVersion).toBe(4)
    expect(task.chapter_id).toBe(8)
    expect(task.status).toBe('pending')
  })
})
