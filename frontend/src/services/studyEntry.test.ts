import { describe, expect, it } from 'vitest'
import { studyTaskRoute } from './studyEntry'

describe('studyTaskRoute', () => {
  it('routes a chapter task into the single lesson page', () => {
    expect(studyTaskRoute({
      id: 201,
      goal_id: 12,
      chapter_id: 101,
      material_id: 9,
      task_type: 'learn',
      status: 'pending',
    })).toBe('/lesson/12/101')
  })

  it('keeps the reader fallback only for legacy tasks without a goal', () => {
    expect(studyTaskRoute({
      id: 202,
      chapter_id: 101,
      material_id: 9,
      task_type: 'learn',
      status: 'pending',
    })).toBe('/materials?id=9&chapter=101&task=202')
  })

  it('keeps review and remediation routes unchanged', () => {
    expect(studyTaskRoute({ id: 203, task_type: 'review', status: 'pending' })).toBe('/review')
    expect(studyTaskRoute({
      id: 204,
      parent_task_id: 88,
      planner_origin: 'remediation',
      status: 'pending',
    })).toBe('/practice/88')
  })
})
