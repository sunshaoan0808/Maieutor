import { describe, expect, it } from 'vitest'
import { taskSourceRef, taskSourceText } from './taskSourceLink'

describe('taskSourceRef', () => {
  it('prefers source_ref material/chapter/page', () => {
    const task = {
      material_id: 1,
      chapter_id: 2,
      source_ref: { v: 1, material_id: 9, chapter_id: 38, page: 12 },
    }
    expect(taskSourceRef(task)).toEqual({ to: '/materials?id=9&chapter=38', page: 12 })
    expect(taskSourceText(task)).toBe('回到原文 · 第 12 页')
  })

  it('falls back to task material_id/chapter_id without source_ref', () => {
    const task = { material_id: 9, chapter_id: 38, source_ref: null }
    expect(taskSourceRef(task)).toEqual({ to: '/materials?id=9&chapter=38', page: null })
    expect(taskSourceText(task)).toBe('回到原文')
  })

  it('returns null when no valid material id', () => {
    expect(taskSourceRef({ chapter_id: 3 })).toBeNull()
    expect(taskSourceRef({ material_id: 0 })).toBeNull()
    expect(taskSourceText({})).toBe('')
  })
})
