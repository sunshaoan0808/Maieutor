import { getLocale } from '../../i18n'
import { getCoachPreferences, type CoachPreferences } from '../../services/coachApi'
import { isDesktopReminderAvailable } from '../../services/desktopReminder'
import { captureApiSession } from '../../services/sessionScope'
import type { PomodoroRecord } from '../../stores/pomodoroStore'

let audio: AudioContext | undefined
/** Called from the Start click so browsers can unlock audio before the timer ends. */
export function prepareFocusSound() {
  try {
    if (typeof AudioContext === 'undefined') return
    audio ??= new AudioContext()
    void audio.resume().catch(() => undefined)
  } catch { /* Timers also work when audio is unavailable. */ }
}

export function inQuietHours(prefs: CoachPreferences | null, now = new Date()): boolean {
  if (!prefs?.quiet_hours_start || !prefs.quiet_hours_end) return false
  try {
    const time = new Intl.DateTimeFormat('en-GB', {
      timeZone: prefs.time_zone, hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
    }).format(now)
    const start = prefs.quiet_hours_start.slice(0, 5)
    const end = prefs.quiet_hours_end.slice(0, 5)
    return start <= end ? time >= start && time < end : time >= start || time < end
  } catch { return false }
}

function playDoubleTone() {
  if (!audio || audio.state !== 'running') return
  for (const [delay, frequency] of [[0, 660], [0.16, 880]]) {
    const oscillator = audio.createOscillator()
    const gain = audio.createGain()
    oscillator.frequency.value = frequency
    oscillator.connect(gain); gain.connect(audio.destination)
    const start = audio.currentTime + delay
    gain.gain.setValueAtTime(0, start)
    gain.gain.linearRampToValueAtTime(0.12, start + 0.015)
    gain.gain.exponentialRampToValueAtTime(0.001, start + 0.14)
    oscillator.start(start); oscillator.stop(start + 0.15)
  }
}

export async function signalFocusCompletion(record: PomodoroRecord, soundEnabled: boolean) {
  const session = captureApiSession()
  const en = getLocale() === 'en-US'
  const oldTitle = document.title
  const doneTitle = en ? '✓ Focus done · Maieutor' : '✓ 专注完成 · 启问'
  document.title = doneTitle
  const restore = () => {
    if (document.hidden) return
    if (document.title === doneTitle) document.title = oldTitle
    document.removeEventListener('visibilitychange', restore)
    window.removeEventListener('focus', restore)
  }
  document.addEventListener('visibilitychange', restore)
  window.addEventListener('focus', restore)
  const prefs = await getCoachPreferences().catch(() => null)
  if (session.signal.aborted || inQuietHours(prefs)) return
  if (soundEnabled) playDoubleTone()
  // A native reminder is already scheduled by the timer; don't duplicate it.
  if (isDesktopReminderAvailable() || !prefs?.desktop_notifications_enabled
      || typeof Notification === 'undefined' || Notification.permission !== 'granted') return
  try {
    new Notification(en ? 'Focus complete' : '专注完成', {
      body: `${record.taskName} · ${record.duration} ${en ? 'min' : '分钟'}`,
      tag: `focus-${record.id}`, silent: !soundEnabled,
    })
  } catch { /* Browser notifications are optional; the summary remains visible. */ }
}
