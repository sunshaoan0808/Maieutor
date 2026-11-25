// Keep automatically managed IANA time zones in sync on login and page reactivation.
import { getCoachPreferences, updateCoachPreferences } from './coachApi'
import { queryClient } from '../app/queryClient'

const DATE_AFFECTED_QUERIES = new Set(['agent', 'coach', 'goals', 'learning', 'review', 'plans', 'pomodoro', 'interventions'])

export function invalidateZoneQueries(includeCoachPreferences = true): void {
  // A timezone change shifts the meaning of Today and local-day aggregates.
  void queryClient.invalidateQueries({
    predicate: query => {
      const key = String(query.queryKey[0])
      return (includeCoachPreferences || key !== 'coach') && DATE_AFFECTED_QUERIES.has(key)
    },
  })
}

const pending = new Map<number, Promise<void>>()

export function syncBrowserTimeZone(userId: number): Promise<void> {
  const previous = pending.get(userId)
  if (previous) return previous
  const current = (async () => {
    try {
      const detected = Intl.DateTimeFormat().resolvedOptions().timeZone
      // UTC usually means an unknown browser zone; do not override a user's setting.
      if (!detected || detected === 'UTC') return
      const preferences = await getCoachPreferences()
      if (!preferences || preferences.time_zone_auto === false || preferences.time_zone === detected) return
      const updated = await updateCoachPreferences({ time_zone: detected, time_zone_auto: true })
      if (updated?.time_zone === detected) invalidateZoneQueries()
    } catch {
      // Best-effort; time-zone detection must never block auth or page navigation.
    }
  })()
  pending.set(userId, current)
  void current.finally(() => { if (pending.get(userId) === current) pending.delete(userId) })
  return current
}
