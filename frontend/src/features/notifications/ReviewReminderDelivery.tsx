import { useEffect } from 'react'
import { useNavigate } from 'react-router-dom'
import { useAuthStore } from '../../stores/authStore'
import { getCoachPreferences, type CoachPreferences } from '../../services/coachApi'
import { listNotifications, markNotificationRead, type UserNotification } from '../../services/notificationApi'
import { captureApiSession } from '../../services/sessionScope'
import { isBrowserNotificationsEnabled } from '../../services/systemPreferences'
import { isDesktopCoachNotificationAvailable, showDesktopCoachNotification } from '../../services/desktopCoach'
import { parseServerTime } from '../../lib/dates'
import { useCompanion } from '../companion/companionStore'

const FRESH_FOR_MS = 60 * 60_000

function browserAllowed(userId: number) {
  return isBrowserNotificationsEnabled(userId)
    && 'Notification' in window && Notification.permission === 'granted'
}

function quietNow(preferences: CoachPreferences, now: Date) {
  const start = preferences.quiet_hours_start
  const end = preferences.quiet_hours_end
  if (!start || !end || start === end) return false
  let clock: string
  try {
    const parts = new Intl.DateTimeFormat('en-GB', {
      timeZone: preferences.time_zone, hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
    }).formatToParts(now)
    const hour = parts.find(p => p.type === 'hour')?.value
    const minute = parts.find(p => p.type === 'minute')?.value
    if (!hour || !minute) throw new Error('missing time parts')
    clock = `${hour}:${minute}`
  } catch {
    const hour = String(now.getHours()).padStart(2, '0')
    const minute = String(now.getMinutes()).padStart(2, '0')
    clock = `${hour}:${minute}`
  }
  return start < end ? start <= clock && clock < end : clock >= start || clock < end
}

/** One delivery per bell entry on this device, across foreground and background. */
export async function deliverReviewReminder(item: UserNotification, userId: number,
  preferences: CoachPreferences, openReview: () => void, now = new Date()): Promise<boolean> {
  if (item.kind !== 'review' || item.read || !preferences.review_reminder_enabled || quietNow(preferences, now)) return false
  const createdAt = parseServerTime(item.created_at)?.getTime()
  if (createdAt === undefined || createdAt > now.getTime() || now.getTime() - createdAt >= FRESH_FOR_MS) return false
  const key = 'mx_review_delivery:' + userId
  if (localStorage.getItem(key) === String(item.id)) return false

  if (document.visibilityState !== 'hidden') {
    const accepted = useCompanion.getState().say({
      kind: 'review', notificationId: item.id, expiresAt: createdAt + FRESH_FOR_MS,
      title: item.title, body: item.body, route: '/review', actionLabel: item.action_label,
    }, userId)
    if (accepted) localStorage.setItem(key, String(item.id))
    return accepted
  }

  const desktop = preferences.desktop_notifications_enabled && isDesktopCoachNotificationAvailable()
  if (!desktop && !browserAllowed(userId)) return false
  // Reserve before handing off to the user's existing background delivery channel.
  localStorage.setItem(key, String(item.id))
  if (desktop && await showDesktopCoachNotification({
    id: 'review:' + item.id, title: item.title, body: item.body, route: '/review',
  })) return true
  if (document.visibilityState !== 'hidden' || !browserAllowed(userId)) {
    if (localStorage.getItem(key) === String(item.id)) localStorage.removeItem(key)
    return false
  }
  const notification = new Notification(item.title, { body: item.body, tag: 'review:' + userId + ':' + item.id })
  notification.onclick = () => { window.focus(); openReview(); notification.close() }
  return true
}

/** Runs in the signed-in shell, without requesting desktop notification permission. */
export function ReviewReminderDelivery() {
  const userId = useAuthStore(state => state.user?.id)
  const orbEnabled = useCompanion(state => state.enabled)
  const navigate = useNavigate()
  useEffect(() => {
    if (!userId) return
    const scope = captureApiSession()
    let active = true
    let busy = false
    const check = async () => {
      const canDeliver = document.visibilityState === 'hidden'
        ? isDesktopCoachNotificationAvailable() || browserAllowed(userId)
        : useCompanion.getState().enabled
      if (!active || busy || !canDeliver) return
      busy = true
      try {
        const preferences = await getCoachPreferences()
        scope.assertActive()
        if (!active || !preferences?.review_reminder_enabled) return
        const page = await listNotifications({ unreadOnly: true, limit: 20 }, scope.signal, scope)
        scope.assertActive()
        if (!active) return
        const latest = page.items.find(item => item.kind === 'review')
        if (latest) await deliverReviewReminder(latest, userId, preferences, () => {
          if (!active || scope.signal.aborted) return
          navigate('/review')
          void markNotificationRead(latest.id, scope).catch(() => undefined)
        })
      } catch {
        // The server's bell entry remains available; a later poll retries.
      } finally { busy = false }
    }
    void check()
    const timer = window.setInterval(() => void check(), 60_000)
    document.addEventListener('visibilitychange', check)
    window.addEventListener('focus', check)
    return () => {
      active = false
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange', check)
      window.removeEventListener('focus', check)
    }
  }, [userId, orbEnabled, navigate])
  return null
}
