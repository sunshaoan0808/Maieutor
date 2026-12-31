import { getLocale, tr, trf } from '../i18n'

const PLAIN_DAY = /^(\d{4})-(\d{2})-(\d{2})$/
const TIMEZONE_SUFFIX = /(Z|[+-]\d{2}:?\d{2})$/i
const DAY_MS = 86_400_000

export type DueTone = 'overdue' | 'today' | 'soon'

export interface DueLabel {
  text: string
  tone?: DueTone
}

function validPlainDay(value: string): boolean {
  const match = PLAIN_DAY.exec(value)
  if (!match) return false
  const year = Number(match[1])
  const month = Number(match[2])
  const day = Number(match[3])
  const date = new Date(Date.UTC(year, month - 1, day))
  return date.getUTCFullYear() === year && date.getUTCMonth() === month - 1 && date.getUTCDate() === day
}

function dayNumber(value: string): number | null {
  if (!validPlainDay(value)) return null
  const [year, month, day] = value.split('-').map(Number)
  return Date.UTC(year, month - 1, day) / DAY_MS
}

function displayDay(value: string): string {
  const [year, month, day] = value.split('-').map(Number)
  if (getLocale() === 'en-US') {
    return new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' })
      .format(new Date(Date.UTC(year, month - 1, day)))
  }
  return `${month}月${day}日`
}

/** Locale-aware plain calendar-day label (no UTC midnight drift). */
export function formatMonthDay(day: string): string {
  return validPlainDay(day) ? displayDay(day) : '—'
}

export function formatWeekday(day: string, style: 'short' | 'long' = 'short'): string {
  if (!validPlainDay(day)) return '—'
  const [y, m, d] = day.split('-').map(Number)
  return new Intl.DateTimeFormat(getLocale(), { weekday: style, timeZone: 'UTC' })
    .format(new Date(Date.UTC(y, m - 1, d)))
}

export function formatFullDay(day: string): string {
  return getLocale() === 'en-US'
    ? `${formatWeekday(day, 'long')}, ${formatMonthDay(day)}`
    : `${formatMonthDay(day)} ${formatWeekday(day, 'long')}`
}

export function formatMonth(month: string): string {
  if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(month)) return '—'
  const [y, m] = month.split('-').map(Number)
  if (getLocale() === 'zh-CN') return `${y}年${m}月`
  return new Intl.DateTimeFormat('en-US', { year: 'numeric', month: 'long', timeZone: 'UTC' })
    .format(new Date(Date.UTC(y, m - 1, 1)))
}

export function formatNumber(value: number): string {
  return new Intl.NumberFormat(getLocale()).format(value)
}

/** Format a Date as a local calendar day without UTC date drift. */
export function localDay(date = new Date()): string {
  const year = date.getFullYear()
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const day = String(date.getDate()).padStart(2, '0')
  return `${year}-${month}-${day}`
}

/** Interpret a YYYY-MM-DD calendar day in the viewer's local zone (never UTC midnight). */
export function fromLocalDay(day: string): Date {
  if (!validPlainDay(day)) throw new RangeError(`Invalid calendar day: ${day}`)
  const [year, month, date] = day.split('-').map(Number)
  return new Date(year, month - 1, date)
}

/** Advance the calendar rather than adding 24 hours across a DST boundary. */
export function addDays(day: string, amount: number): string {
  if (!Number.isInteger(amount)) throw new RangeError('Day offset must be an integer')
  const [year, month, date] = day.split('-').map(Number)
  if (!validPlainDay(day)) throw new RangeError(`Invalid calendar day: ${day}`)
  return localDay(new Date(year, month - 1, date + amount))
}

/** Construct a Date from a known millisecond epoch, not a server date string. */
export function epochDate(epochMilliseconds: number): Date {
  return new Date(epochMilliseconds)
}

/** Serialize a known millisecond epoch into a UTC instant. */
export function epochIso(epochMilliseconds: number): string {
  return epochDate(epochMilliseconds).toISOString()
}

/** Backend datetimes without an explicit offset are UTC. */
export function parseServerTime(value: string | null | undefined): Date | null {
  const input = value?.trim()
  if (!input) return null
  const normalized = input.replace(/^(\d{4}-\d{2}-\d{2})\s+(\d{2}:)/, '$1T$2')
  const date = new Date(TIMEZONE_SUFFIX.test(normalized) ? normalized : `${normalized}Z`)
  return Number.isNaN(date.getTime()) ? null : date
}

/** Convert a plain day or backend timestamp to its local calendar day. */
export function toLocalDay(value: string | null | undefined): string | null {
  const input = value?.trim()
  if (!input) return null
  if (PLAIN_DAY.test(input)) return validPlainDay(input) ? input : null
  const date = parseServerTime(input)
  return date ? localDay(date) : null
}

/** Calendar-day distance from `today` to `value`. */
export function dayDiff(value: string | null | undefined, today: string = localDay()): number | null {
  const target = toLocalDay(value)
  if (!target) return null
  const targetDay = dayNumber(target)
  const baseDay = dayNumber(today)
  return targetDay == null || baseDay == null ? null : targetDay - baseDay
}

export function shortDate(value: string | null | undefined): string {
  const day = toLocalDay(value)
  return day ? displayDay(day) : '—'
}

export function formatDateTime(value: Date | string | null | undefined): string {
  return formatStamp(value)
}

export function formatStamp(value: Date | string | null | undefined): string {
  const date = value instanceof Date ? value : parseServerTime(value)
  if (!date || Number.isNaN(date.getTime())) return '—'
  if (getLocale() === 'en-US') {
    return new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }).format(date)
  }
  const hour = String(date.getHours()).padStart(2, '0')
  const minute = String(date.getMinutes()).padStart(2, '0')
  return `${date.getMonth() + 1}月${date.getDate()}日 ${hour}:${minute}`
}

export function minutesSince(value: string | null | undefined, now = Date.now()): number | null {
  const start = parseServerTime(value)
  if (!start) return null
  return Math.max(0, Math.floor((now - start.getTime()) / 60_000))
}

export function dueLabel(
  value: string | null | undefined,
  today: string = localDay(),
  completed = false,
): DueLabel | null {
  const day = toLocalDay(value)
  const diff = dayDiff(value, today)
  if (!day || diff == null) return null
  if (completed) return { text: displayDay(day) }
  if (diff < 0) return { text: trf('逾期 {0} 天', [Math.abs(diff)]), tone: 'overdue' }
  if (diff === 0) return { text: tr('今天'), tone: 'today' }
  if (diff === 1) return { text: tr('明天'), tone: 'soon' }
  if (diff <= 3) return { text: trf('{0} 天后', [diff]), tone: 'soon' }
  return { text: displayDay(day) }
}

export function deadlineLabel(value: string | null | undefined, today: string = localDay()): DueLabel | null {
  const diff = dayDiff(value, today)
  if (diff == null) return null
  if (diff < 0) return { text: trf('已过期 {0} 天', [Math.abs(diff)]), tone: 'overdue' }
  if (diff === 0) return { text: tr('今天截止'), tone: 'today' }
  return { text: trf('还剩 {0} 天', [diff]), tone: diff <= 3 ? 'soon' : undefined }
}
