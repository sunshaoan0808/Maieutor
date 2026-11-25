/** Loading failure must never be interpreted as a successful empty schedule. */
export type TodaySource = 'dashboard' | 'goals' | 'tasks' | 'reviews'
export type TodayQueryState = 'loading' | 'error' | 'stale' | 'ready'
export interface TodayQuerySnapshot {
  data: unknown
  isLoading: boolean
  isError: boolean
}

export function todayQueryState(query: TodayQuerySnapshot): TodayQueryState {
  if (query.isError) return query.data === undefined ? 'error' : 'stale'
  if (query.data === undefined || query.isLoading) return 'loading'
  return 'ready'
}

export function deriveTodayAvailability(
  queries: Record<TodaySource, TodayQuerySnapshot>,
) {
  const criticalStates: Record<TodaySource, TodayQueryState> = {
    dashboard: todayQueryState(queries.dashboard),
    goals: todayQueryState(queries.goals),
    tasks: todayQueryState(queries.tasks),
    reviews: todayQueryState(queries.reviews),
  }
  return {
    criticalStates,
    recommendationsReady: Object.values(criticalStates).every(state => state === 'ready'),
    queueKnownEmpty: criticalStates.tasks === 'ready' && criticalStates.reviews === 'ready'
      && Array.isArray(queries.tasks.data) && queries.tasks.data.length === 0
      && Array.isArray(queries.reviews.data) && queries.reviews.data.length === 0,
    allUnavailable: Object.values(criticalStates).every(state => state === 'error'),
  }
}
