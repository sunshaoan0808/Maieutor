import { describe, expect, it } from 'vitest'
import { dayPlanContents } from './planTaskSource'

describe('LP2 task source of truth', () => {
  const tasks = [
    { _localId: 'local-A', _serverId: 21, title: 'Read one chapter', status: 'completed' },
    { _localId: 'local-B', _serverId: 22, title: 'Repeat concept', status: 'pending' },
    { _localId: 'local-C', _serverId: null, title: 'Local pending task', status: 'in_progress' },
  ]

  it('shows every dated Task even when plan Markdown has no task markers', () => {
    const view = dayPlanContents('# 2026-10-14\n## Reflection\nI learned today', tasks)
    expect(view.tasks).toHaveLength(3)
    expect(view.done).toBe(1)
    expect(view.total).toBe(3)
    expect(view.ratio).toBeCloseTo(1 / 3)
    expect(view.notes).toHaveLength(0)
  })

  it('deduplicates linked tasks and trusts offline status, not stale Markdown', () => {
    const plan = '- [ ] Read one chapter <!-- task:21:v1 -->\n'
      + '- [x] Read one chapter <!-- task:21:v1 -->\n'
      + '- [ ] Reflect on confusion\n'
    const view = dayPlanContents(plan, tasks)
    expect(view.tasks).toHaveLength(3)
    expect(view.tasks[0]).toMatchObject({ localId: 'local-A', done: true })
    expect(view.notes.map(note => note.title)).toEqual(['Reflect on confusion'])
    expect(view.total).toBe(3)
    expect(view.done).toBe(1)
  })

  it('shows unpulled server Task via document marker', () => {
    const view = dayPlanContents('- [x] Finished something <!-- task:99:v5 -->',[])
    expect(view.tasks).toHaveLength(1)
    expect(view.tasks[0].documentLine).toBe(0)
    expect(view.tasks[0].done).toBe(true)
    expect(view.notes).toHaveLength(0)
  })

  it('handwritten Markdown notes are not counted as completed tasks', () => {
    const view = dayPlanContents('- [x] Handwritten note\n- [ ] Other note',[])
    expect(view.total).toBe(0)
    expect(view.notes).toHaveLength(2)
  })
})
