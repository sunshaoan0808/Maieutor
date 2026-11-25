import { describe, expect, it } from 'vitest'
import { asEvaluationTask, requiresTaskEvaluation } from './taskEvaluation'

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
  it('preserves server identity and version for today tasks before offline pull finishes', () => {
    const task = asEvaluationTask({ id: 17, goal_id: 2, title: 'Vectors', status: 'pending',
      sync_version: 4, chapter_id: 8, task_type: 'learn' })
    expect(task._serverId).toBe(17)
    expect(task._serverVersion).toBe(4)
    expect(task.chapter_id).toBe(8)
    expect(task.status).toBe('pending')
  })
})
