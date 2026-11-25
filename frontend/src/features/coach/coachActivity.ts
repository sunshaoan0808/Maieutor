/** One browser session, shared by full coach and quick chat; keyed by account. */
export const CONTINUOUS_GAP_MS = 15 * 60_000
export const BREAK_PERIOD_MS = 2 * 60 * 60_000
const eventName = 'mx-coach-activity'
interface Activity { start: number; last: number; notified: number; acknowledged: number }
const memory = new Map<number, string>()
const key = (id: number) => 'mx_coach_activity:' + id

function read(id: number): Activity | null {
  try {
    let raw: string | null | undefined
    try { raw = sessionStorage.getItem(key(id)) } catch { raw = memory.get(id) }
    const value = JSON.parse(raw ?? 'null')
    if (value && ['start', 'last', 'notified', 'acknowledged'].every(field =>
      Number.isFinite(value[field]) && value[field] >= 0)) return value
  } catch { /* Corrupt or unavailable storage starts a new session. */ }
  return null
}
function write(id: number, state: Activity) {
  const value = JSON.stringify(state)
  memory.set(id, value)
  try { sessionStorage.setItem(key(id), value) } catch { /* Keep this tab's fallback. */ }
  window.dispatchEvent(new Event(eventName))
}
export function recordCoachActivity(id: number | null, now = Date.now()) {
  if (id === null) return
  let state = read(id)
  if (!state || now < state.last || now - state.last > CONTINUOUS_GAP_MS)
    state = { start: now, last: now, notified: 0, acknowledged: 0 }
  state.last = now
  state.notified = Math.max(state.notified, Math.floor((now - state.start) / BREAK_PERIOD_MS))
  write(id, state)
}
export function claimBreakNotice(id: number, now = Date.now()) {
  const state = read(id)
  if (!state || now < state.last || now - state.last > CONTINUOUS_GAP_MS) return
  const period = Math.floor((now - state.start) / BREAK_PERIOD_MS)
  if (period > state.notified) write(id, { ...state, notified: period })
}
export function breakNoticePending(id: number | undefined): boolean {
  if (id === undefined) return false
  const state = read(id)
  return !!state && state.notified > state.acknowledged
}
export function acknowledgeBreakNotice(id: number) {
  const state = read(id)
  if (state) write(id, { ...state, acknowledged: state.notified })
}
export function subscribeCoachActivity(listener: () => void) {
  window.addEventListener(eventName, listener)
  window.addEventListener('storage', listener)
  return () => { window.removeEventListener(eventName, listener); window.removeEventListener('storage', listener) }
}
