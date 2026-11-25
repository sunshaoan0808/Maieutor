import { describe, expect, it } from 'vitest'
import { deriveTodayAvailability, todayQueryState, type TodayQuerySnapshot, type TodaySource } from './todayAvailability'

const ready = (data: unknown): TodayQuerySnapshot => ({ data, isLoading: false, isError: false })
function sources(): Record<TodaySource, TodayQuerySnapshot> {
  return { dashboard: ready({}), goals: ready({}), tasks: ready([]), reviews: ready([]) }
}

describe('Today partial-data contract', () => {
  it.each(['tasks', 'reviews'] as const)('a first-load %s failure never means an empty day', source => {
    const queries = sources()
    queries[source] = { data: undefined, isLoading: false, isError: true }
    const state = deriveTodayAvailability(queries)
    expect(state.criticalStates[source]).toBe('error')
    expect(state.queueKnownEmpty).toBe(false)
    expect(state.recommendationsReady).toBe(false)
    expect(state.allUnavailable).toBe(false)
  })
  it('marks cached errors as stale while preserving the actual cached data', () => {
    const queries = sources()
    const tasks = [{ id: 42, title: 'Existing assignment' }]
    queries.tasks = { data: tasks, isLoading: false, isError: true }
    const state = deriveTodayAvailability(queries)
    expect(state.criticalStates.tasks).toBe('stale')
    expect(queries.tasks.data).toEqual(tasks)
    expect(state.queueKnownEmpty).toBe(false)
    expect(state.recommendationsReady).toBe(false)
  })
  it('restores accurate empty state and recommendations after a successful retry', () => {
    const queries = sources()
    queries.reviews = { data: undefined, isLoading: false, isError: true }
    expect(deriveTodayAvailability(queries).queueKnownEmpty).toBe(false)
    queries.reviews = ready([])
    expect(deriveTodayAvailability(queries)).toMatchObject({
      queueKnownEmpty: true, recommendationsReady: true, allUnavailable: false,
    })
  })
  it('waits for loading sources without claiming a service failure or empty schedule', () => {
    const queries = sources()
    queries.tasks = { data: undefined, isLoading: true, isError: false }
    expect(todayQueryState(queries.tasks)).toBe('loading')
    expect(deriveTodayAvailability(queries)).toMatchObject({
      queueKnownEmpty: false, recommendationsReady: false, allUnavailable: false,
    })
  })
  it('keeps valid task data accessible when both overview queries fail', () => {
    const queries = sources()
    queries.dashboard = queries.goals = { data: undefined, isLoading: false, isError: true }
    queries.tasks = ready([{ id: 42 }])
    expect(deriveTodayAvailability(queries).allUnavailable).toBe(false)
  })
})
