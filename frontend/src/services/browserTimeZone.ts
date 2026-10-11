// Capture the browser's IANA time zone without overwriting a configured zone.
import { getCoachPreferences, updateCoachPreferences } from './coachApi'

export async function syncBrowserTimeZone(userId: number): Promise<void> {
  const key = `mx-browser-tz-initialized:${userId}`
  try {
    if (localStorage.getItem(key) === '1') return
    const detected = Intl.DateTimeFormat().resolvedOptions().timeZone
    if (!detected || detected === 'UTC') {
      localStorage.setItem(key, '1')
      return
    }
    const preferences = await getCoachPreferences()
    if (!preferences) return
    if (preferences.time_zone && preferences.time_zone !== 'UTC') {
      localStorage.setItem(key, '1')
      return
    }
    const updated = await updateCoachPreferences({ time_zone: detected })
    if (updated?.time_zone === detected) localStorage.setItem(key, '1')
  } catch {
    // Time-zone sync is best-effort; it must not block login.
  }
}
